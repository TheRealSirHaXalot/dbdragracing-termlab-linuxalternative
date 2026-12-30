# SPDX-License-Identifier: GPL-3.0-or-later
"""Portable exports of completed rounds, preserving original lane and run numbers."""
import copy
import csv
import io
import json
import os
from pathlib import Path
import tempfile


def export_results(path, history, record_index=None, lane_index=None):
    if lane_index is not None and record_index is None:
        raise ValueError('Select a round for the competitor export')
    selected=list(enumerate(history)) if record_index is None else [(record_index,history[record_index])]
    rounds=[]
    for index,record in selected:
        result=copy.deepcopy(record)
        result['run_number']=index+1
        lanes=list(enumerate(result['lanes']))
        if lane_index is not None:lanes=[lanes[lane_index]]
        result['lanes']=[dict(lane,lane_number=number+1) for number,lane in lanes]
        rounds.append(result)
    if not rounds:raise ValueError('No completed results to export')
    scope='single' if lane_index is not None else 'round' if record_index is not None else 'all'
    path=Path(path)
    if path.suffix.lower()=='.json':
        text=json.dumps({'version':1,'scope':scope,'rounds':rounds},indent=2,ensure_ascii=False,allow_nan=False)+'\n'
    else:
        fields=['run_number','event','round','mode','completed_utc','duration_seconds','elapsed_seconds',
                'lane','competitor','system','class','score_db','measured_score_db','peak_db','peak_hz',
                'result','disqualified','disqualification_reason','physical_spl_verified']
        buffer=io.StringIO(newline='');writer=csv.DictWriter(buffer,fieldnames=fields)
        writer.writeheader()
        for record in rounds:
            for lane in record['lanes']:
                row=dict(zip(fields,[record['run_number'],record.get('event_title',''),record.get('round_title',''),
                    record['mode'],record.get('completed_utc',''),record['duration'],record['elapsed'],lane['lane_number'],
                    lane['name'],lane['system'],lane['class'],lane.get('score'),lane.get('measured_score',lane.get('score')),
                    lane.get('peak'),lane.get('peak_hz'),lane.get('result',''),lane.get('disqualified',False),
                    lane.get('disqualification_reason',''),(record.get('measurement_context') or {}).get('physical_spl_verified','')]))
                # Names and system descriptions must remain plain text in spreadsheets.
                for key,value in row.items():
                    if isinstance(value,str) and value.startswith(('=','+','-','@','\t','\r','\n')):row[key]="'"+value
                writer.writerow(row)
        text='\ufeff'+buffer.getvalue()
    fd,temp=tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8',newline='') as stream:
            stream.write(text);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        if os.path.exists(temp):os.unlink(temp)
