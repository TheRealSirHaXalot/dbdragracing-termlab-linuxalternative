# SPDX-License-Identifier: GPL-3.0-or-later
"""Two-lane competition state, independent of acquisition and GUI.

Historical presets implement selected documented 2005 scoring rules, not a
complete sanctioned competition. Bass Race uses equal-weight one-second means
of explicitly supplied readings. Scoring equivalence has not been validated.
Missing seconds are unavailable, never invented zeros.
"""
import copy
from datetime import datetime, timezone
import json
import math
import numbers
import os
from pathlib import Path
import tempfile
import time

MODES = ('SPL peak', 'Timed average', 'dB Drag (2005)', 'Bass Race (2005)', 'Deathmatch')
HISTORICAL_MODES = MODES[2:4]


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, numbers.Real) or not math.isfinite(value):
        raise ValueError(label+' must be a finite number')
    return float(value)


def _text(value, label):
    if not isinstance(value, str) or len(value)>512:
        raise ValueError(label+' must be text of at most512 characters')
    return value


def peak_frequency_label(lane,mode):
    hz=lane.get('peak_hz');peak=lane.get('peak')
    if hz is None or peak is None:return ''
    if mode in ('Timed average','Bass Race (2005)'):
        return f'Peak {peak:.1f} dB · {hz:.1f} Hz'
    return f'Peak at {hz:.1f} Hz'


def audience_frequency(snapshot,index):
    lane=snapshot['lanes'][index]
    if not lane.get('active',True):return None,'Hz'
    if snapshot['state']=='finished' and lane.get('peak_hz') is not None:
        return lane['peak_hz'],'PEAK Hz'
    frequencies=snapshot.get('live_frequencies',[None,None])
    value=frequencies[index] if index<len(frequencies) else None
    if value is None:value=lane.get('current_hz')
    return value,'Hz'


class CompetitionState:
    def __init__(self, mode='SPL peak', duration=30.0, lanes=None, clock=None,
                 event_title='', round_title='', lane_count=2, idle_results=False, round_measurement_only=True, countdown_enabled=True):
        if type(idle_results) is not bool:raise ValueError("Idle results must be a boolean")
        if type(round_measurement_only) is not bool:raise ValueError("Round measurement option must be a boolean")
        if type(countdown_enabled) is not bool:raise ValueError("Countdown option must be a boolean")
        self.countdown_enabled = countdown_enabled
        self.round_measurement_only = round_measurement_only
        self.idle_results = idle_results
        self._clock = clock or time.monotonic
        self.event_title = _text(event_title, 'Event title')
        self.round_title = _text(round_title, 'Round title')
        self.mode = 'SPL peak'
        self.duration = 30.0
        self.lane_count = 2
        self.state = 'ready'
        self._elapsed = 0.0
        self._started = None
        self._countdown_end = None
        self.measurement_context = None
        self._history = []
        self._recorded = False
        self.lanes = [self._new_lane('Lane1'), self._new_lane('Lane2')]
        self.configure(mode=mode, duration=duration, lane_count=self._validate_lane_count(lane_count))
        if lanes is not None:
            if not isinstance(lanes, (list, tuple)) or len(lanes)!=2:
                raise ValueError('Exactly two lane configurations are required')
            for index, lane in enumerate(lanes):
                self.set_lane(index, name=lane.get('name',f'Lane{index+1}'), system=lane.get('system',''),
                              class_name=lane.get('class',lane.get('class_name','')),
                              class_ceiling=lane.get('class_ceiling'))

    @staticmethod
    def _new_lane(name):
        return {'name': name, 'system': '', 'class': '', 'class_ceiling': None,
                'current': None, 'peak': None, 'current_hz':None, 'peak_hz':None, '_mean': None, 'sample_count': 0,
                'missing_feed_count': 0, '_buckets': {}, '_invalid_buckets': set(), '_administrative_override':False, 'disqualified': False,
                'disqualification_reason': ''}

    @staticmethod
    def _index(index):
        if isinstance(index,bool) or not isinstance(index,int) or index not in (0,1):
            raise ValueError('Lane index must be0 or1')
        return index

    def set_lane(self, index, **fields):
        lane = self.lanes[self._index(index)]
        allowed = {'name','system','class_name','class_ceiling'}
        if set(fields)-allowed:
            raise ValueError('Unknown lane field')
        updated = {}
        for key, value in fields.items():
            if key=='class_ceiling':
                updated[key] = None if value is None else _number(value,'Class ceiling')
            else:
                updated['class' if key=='class_name' else key] = _text(value,key)
        class_changed = any(updated.get(key,lane[key])!=lane[key] for key in ('class','class_ceiling'))
        if self.state in ('countdown','running','paused') and class_changed:
            raise ValueError('Finish or reset the round before changing class settings')
        metadata_changed = any(lane[key]!=value for key,value in updated.items())
        if self.state=='finished' and metadata_changed:
            self.reset()
            lane = self.lanes[index]
        lane.update(updated)

    @staticmethod
    def _validate_lane_count(value):
        if isinstance(value,bool) or not isinstance(value,int) or value not in (1,2):
            raise ValueError('Competition lane count must be1 or2')
        return value

    def set_lane_count(self,lane_count):
        self.configure(lane_count=self._validate_lane_count(lane_count))

    def configure(self, mode=None, duration=None, lane_count=None):
        if self.state in ('countdown','running','paused'):
            raise ValueError('Finish or reset the round before changing its mode')
        mode = self.mode if mode is None else mode
        if mode not in MODES:
            raise ValueError('Unknown competition mode')
        duration = self.duration if duration is None else _number(duration,'Round duration')
        if not 0<duration<=86400:
            raise ValueError('Round duration must be positive and at most86400 seconds')
        duration = 30.0 if mode in HISTORICAL_MODES else duration
        lane_count = self.lane_count if lane_count is None else self._validate_lane_count(lane_count)
        changed = mode!=self.mode or duration!=self.duration or lane_count!=self.lane_count
        if changed and self.state=='finished':
            self.reset()
        self.mode = mode
        if lane_count!=self.lane_count:
            self.reset()
        self.duration = duration
        self.lane_count = lane_count

    def _now(self):
        now = _number(self._clock(),'Monotonic time')
        if self._started is not None and now<self._started:
            raise ValueError('Monotonic clock moved backwards')
        return now

    def _time(self):
        elapsed = self._elapsed
        if self.state=='running':
            elapsed += self._now()-self._started
        return min(self.duration,elapsed)

    def _finish(self, elapsed):
        self._elapsed = min(self.duration,elapsed)
        self._started = None
        self.state = 'finished'
        self._check_breakout()
        if not self._recorded:
            record = self._snapshot()
            record['lanes'] = record['lanes'][:self.lane_count]
            record['completed_utc'] = datetime.now(timezone.utc).isoformat()
            self._history.append(record)
            del self._history[:-100]
            self._recorded = True

    def tick(self):
        if self.state=='countdown' and self._now()>=self._countdown_end:
            self.state='ready'
            self.start()
        if self.state=='running' and self._time()>=self.duration:
            self._finish(self.duration)
        else:
            self._check_breakout()
        return self.state

    def begin_countdown(self,seconds=10):
        seconds=_number(seconds,'Countdown')
        if seconds<=0:raise ValueError('Countdown must be positive')
        if self.state not in ('ready','finished'):raise ValueError('Round is already active')
        self.reset()
        self._countdown_end=self._now()+seconds
        self.state='countdown'

    def start(self):
        if self.state not in ('ready','finished'):
            raise ValueError('Round is already active')
        self.reset()
        self._started = self._now()
        self.state = 'running'

    def pause(self):
        self.tick()
        if self.state!='running':
            raise ValueError('Only a running round can pause')
        self._elapsed = self._time()
        self._started = None
        self.state = 'paused'

    def resume(self):
        if self.state!='paused':
            raise ValueError('Only a paused round can resume')
        self._started = self._now()
        self.state = 'running'

    def reset(self):
        self.measurement_context=None
        self._countdown_end=None
        self.state = 'ready'
        self._elapsed = 0.0
        self._started = None
        self._recorded = False
        for index,lane in enumerate(self.lanes):
            settings = {key:lane[key] for key in ('name','system','class','class_ceiling')}
            self.lanes[index] = dict(self._new_lane(settings['name']),**settings)

    def finish(self):
        self.tick()
        if self.state=='finished':
            return
        if self.state not in ('running','paused'):
            raise ValueError('No active round to finish')
        self._finish(self._time())

    def feed(self, scores, frequencies=None, measurement_context=None):
        allowed_lengths = (1,2) if self.lane_count==1 else (2,)
        if not isinstance(scores,(list,tuple)) or len(scores) not in allowed_lengths:
            raise ValueError('Scores must match the active competition lanes')
        scores = [None if score is None else _number(score,'Score') for score in scores[:self.lane_count]]
        if frequencies is None:frequencies=[None]*len(scores)
        if not isinstance(frequencies,(list,tuple)) or len(frequencies) not in allowed_lengths:
            raise ValueError('Frequencies must match the active competition lanes')
        frequencies=list(frequencies[:self.lane_count])+[None]*(2-self.lane_count)
        scores += [None]*(2-self.lane_count)
        for score,hz in zip(scores,frequencies):
            if hz is not None and (_number(hz,'Frequency')<0 or score is None):
                raise ValueError('Frequency requires a measured SPL and cannot be negative')
        self.tick()
        if measurement_context is not None and self.state=='running':
            if not isinstance(measurement_context,dict) or type(measurement_context.get('physical_spl_verified')) is not bool:
                raise ValueError('Measurement context must declare physical validation')
            # A round containing any estimates must remain marked as such.
            if self.measurement_context is None or not measurement_context['physical_spl_verified']:
                self.measurement_context=copy.deepcopy(measurement_context)
        elapsed = self._time()
        for index,(lane,score) in enumerate(zip(self.lanes,scores)):
            lane['current'] = score
            lane['current_hz'] = frequencies[index]
            if index>=self.lane_count:
                continue
            if self.state!='running':
                continue
            if score is None:
                lane['missing_feed_count'] += 1
                lane['_invalid_buckets'].add(min(int(elapsed),math.ceil(self.duration)-1))
                continue
            if lane['peak'] is None or score>lane['peak']:
                lane['peak']=score
                lane['peak_hz']=frequencies[index]
            count = lane['sample_count']
            lane['_mean'] = score if count==0 else lane['_mean']*(count/(count+1))+score/(count+1)
            lane['sample_count'] += 1
            second = min(int(elapsed),math.ceil(self.duration)-1)
            mean,count = lane['_buckets'].get(second,(0.0,0))
            lane['_buckets'][second] = (mean*(count/(count+1))+score/(count+1),count+1)
        self._check_breakout()

    def disqualify(self,index,reason='Manual disqualification'):
        if self.state not in ('running','paused'):
            raise ValueError('Disqualification requires an active round')
        reason = _text(reason,'Disqualification reason')
        index = self._index(index)
        if index>=self.lane_count:
            raise ValueError('Cannot disqualify an inactive competition lane')
        lane = self.lanes[index]
        lane['disqualified'] = True
        lane['disqualification_reason'] = reason

    def _metrics(self,lane):
        elapsed = self._time()
        # An explicitly observed current partial second can contribute to the
        # live average. No value is held across an empty second or a pause.
        seconds = min(math.ceil(self.duration),math.ceil(elapsed))
        seen_seconds = set(lane['_buckets']) | lane['_invalid_buckets']
        if seen_seconds:
            seconds = min(math.ceil(self.duration),max(seconds,max(seen_seconds)+1))
        if self.state=='finished' and self.mode in HISTORICAL_MODES:
            seconds = math.ceil(self.duration)
        observed = [i for i in range(seconds) if i in lane['_buckets'] and i not in lane['_invalid_buckets']]
        average = lane['_mean']
        if self.mode=='Bass Race (2005)':
            average = (sum(lane['_buckets'][i][0]/seconds for i in observed)
                       if seconds and len(observed)==seconds else None)
        score = lane['peak'] if self.mode in ('SPL peak','dB Drag (2005)','Deathmatch') else average
        if self.state=='finished' and self.mode in HISTORICAL_MODES and elapsed<self.duration:
            score = None
        if lane['disqualified']:
            score = 0.0
        return average,score,seconds,len(observed)

    def _check_breakout(self):
        if self.mode!='Bass Race (2005)' or self.state not in ('running','paused','finished'):
            return
        for lane in self.lanes[:self.lane_count]:
            if lane['disqualified'] or lane.get('_administrative_override') or lane['class_ceiling'] is None:
                continue
            average,_,_,_ = self._metrics(lane)
            if average is not None and average>lane['class_ceiling']:
                lane['disqualified'] = True
                lane['disqualification_reason'] = 'Running average exceeded class ceiling'

    def _outcome(self,lanes,elapsed):
        return self._judge_outcome(lanes,elapsed,self.mode,self.state,self.duration,self.lane_count)

    @staticmethod
    def _judge_outcome(lanes,elapsed,mode,state,duration,lane_count):
        for lane in lanes:lane['result']='NO RESULT'
        if (mode!='Deathmatch' or state!='finished' or elapsed<duration or lane_count!=2 or
                len(lanes)!=2 or any(lane.get('peak') is None or not math.isfinite(lane['peak']) or
                                    lane.get('sample_count',0)<1 or not lane.get('score_valid',False) for lane in lanes)):
            return None,'NO RESULT'
        disqualified=[lane.get('disqualified',False) for lane in lanes]
        if all(disqualified):return None,'NO RESULT'
        if any(disqualified):
            winner=1 if disqualified[0] else 0
        elif lanes[0]['peak']==lanes[1]['peak']:
            for lane in lanes:lane['result']='DRAW'
            return None,'DRAW'
        else:
            winner=0 if lanes[0]['peak']>lanes[1]['peak'] else 1
        lanes[winner]['result']='WINNER'
        lanes[1-winner]['result']='DEFEATED'
        return winner,'WINNER'

    def _snapshot(self):
        elapsed = self._time()
        lanes = []
        for index,lane in enumerate(self.lanes):
            average,score,seconds,observed = self._metrics(lane)
            view = {key:copy.deepcopy(value) for key,value in lane.items() if not key.startswith('_')}
            active = index<self.lane_count
            view.update(average=average,score=score,score_valid=score is not None,active=active,
                        expected_seconds=seconds,observed_seconds=observed)
            if not active:
                view.update(current=None,peak=None,current_hz=None,peak_hz=None,average=None,score=None,score_valid=False,
                            sample_count=0,missing_feed_count=0,expected_seconds=0,observed_seconds=0,
                            disqualified=False,disqualification_reason='')
            lanes.append(view)
        winner,outcome=self._outcome(lanes,elapsed)
        return {'winner_lane':winner,'outcome':outcome,'state':self.state,'mode':self.mode,'duration':self.duration,'elapsed':elapsed,'lane_count':self.lane_count,
                'countdown_remaining':max(0.,self._countdown_end-self._now()) if self.state=='countdown' else 0.,
                'round_complete':self.state=='finished' and elapsed>=self.duration,
                'completion_reason':('Duration reached' if elapsed>=self.duration else 'Stopped before full duration') if self.state=='finished' else '',
                'remaining':max(0.0,self.duration-elapsed),'event_title':self.event_title,
                'round_title':self.round_title,'lanes':lanes,
                'averaging':'Equal-weight one-second reading means; missing seconds unavailable' if self.mode=='Bass Race (2005)' else 'Arithmetic mean of valid readings',
                'historical_rules_complete':False,'measurement_context':copy.deepcopy(self.measurement_context)}

    def snapshot(self):
        self.tick()
        return self._snapshot()

    def _history_index(self,index):
        if isinstance(index,bool) or not isinstance(index,int) or not 0<=index<len(self._history):
            raise ValueError('Select a completed history record')
        return index

    def _require_history_idle(self):
        if self.state in ('countdown','running','paused'):
            raise ValueError('Finish or reset the active round before changing history or preparing a rerun')

    @staticmethod
    def _measurement_score(record,lane):
        if 'measured_score' in lane:
            return lane['measured_score'],lane.get('measured_score_valid',lane['measured_score'] is not None)
        if not lane.get('disqualified',False):
            return lane.get('score'),lane.get('score_valid',lane.get('score') is not None)
        # An original in-round DQ already replaced the eligible score with0.
        # Recover its untouched measurement rather than treating that0 as SPL.
        value=lane.get('peak') if record['mode'] in ('SPL peak','dB Drag (2005)','Deathmatch') else lane.get('average')
        if record['mode'] in HISTORICAL_MODES and record['elapsed']<record['duration']:
            value=None
        return value,value is not None

    def _sync_finished_judgement(self,index,record,lane_index):
        if self.state!='finished' or not self._recorded or index!=len(self._history)-1:
            return
        if (self.mode!=record['mode'] or self.duration!=record['duration'] or
                self.lane_count!=record.get('lane_count',2) or self._elapsed!=record['elapsed'] or
                self.event_title!=record['event_title'] or self.round_title!=record['round_title']):
            return
        for current,saved in zip(self.lanes,record['lanes']):
            if any(current.get(key)!=saved.get(key) for key in ('name','system','class','class_ceiling')):
                return
        current=self.lanes[lane_index];saved=record['lanes'][lane_index]
        current['disqualified']=saved['disqualified']
        current['disqualification_reason']=saved['disqualification_reason']
        current['_administrative_override']=True

    def _amend_history(self,record_index,lane_index,reason,disqualified):
        self._require_history_idle()
        record_index=self._history_index(record_index)
        lane_index=self._index(lane_index)
        original=self._history[record_index]
        if lane_index>=len(original['lanes']):
            raise ValueError('Select a participating historical lane')
        reason=_text(reason,'Judge amendment reason').strip()
        if not reason:raise ValueError('A judge amendment requires a reason')
        record=copy.deepcopy(original);lane=record['lanes'][lane_index]
        if not disqualified and not lane.get('disqualified',False):
            raise ValueError('The historical lane is not disqualified')
        previous={'disqualified':lane.get('disqualified',False),
                  'disqualification_reason':lane.get('disqualification_reason',''),
                  'score':lane.get('score'),'score_valid':lane.get('score_valid',lane.get('score') is not None)}
        measured,valid=self._measurement_score(record,lane)
        lane.setdefault('measured_score',measured)
        lane.setdefault('measured_score_valid',valid)
        lane['disqualified']=disqualified
        lane['disqualification_reason']=reason if disqualified else ''
        lane['score']=0.0 if disqualified else lane['measured_score']
        lane['score_valid']=True if disqualified else lane['measured_score_valid']
        record.setdefault('amendments',[]).append({'timestamp_utc':datetime.now(timezone.utc).isoformat(),
            'action':'disqualify' if disqualified else 'restore','lane':lane_index,'reason':reason,'previous':previous})
        winner,outcome=self._judge_outcome(record['lanes'],record['elapsed'],record['mode'],record['state'],
                                           record['duration'],record.get('lane_count',2))
        record.update(winner_lane=winner,outcome=outcome)
        self._history[record_index]=record
        self._sync_finished_judgement(record_index,record,lane_index)
        return copy.deepcopy(record)

    def disqualify_history(self,record_index,lane_index,reason):
        return self._amend_history(record_index,lane_index,reason,True)

    def restore_history_lane(self,record_index,lane_index,reason):
        return self._amend_history(record_index,lane_index,reason,False)

    def clear_history(self):
        self._require_history_idle()
        self._history.clear()
        # Stop showing a finished result after its saved list has been cleared.
        self.reset()

    def prepare_rerun(self,record_index):
        self._require_history_idle()
        record=copy.deepcopy(self._history[self._history_index(record_index)])
        self.reset()
        self.mode=record['mode'];self.duration=record['duration']
        self.lane_count=record.get('lane_count',2)
        self.event_title=record['event_title'];self.round_title=record['round_title']
        for index,lane in enumerate(record['lanes']):
            self.set_lane(index,name=lane['name'],system=lane['system'],class_name=lane['class'],
                          class_ceiling=lane.get('class_ceiling'))
        return self.snapshot()

    def settings(self):
        return {'mode':self.mode,'duration':self.duration,'lane_count':self.lane_count,'idle_results':self.idle_results,'round_measurement_only':self.round_measurement_only,'countdown_enabled':self.countdown_enabled,
                'event_title':_text(self.event_title,'Event title'),
                'round_title':_text(self.round_title,'Round title'),
                'lanes':[{key:lane[key] for key in ('name','system','class','class_ceiling')} for lane in self.lanes]}

    @property
    def history(self):
        return copy.deepcopy(self._history)

    def save(self,path):
        path = Path(path)
        data = json.dumps({'version':1,'settings':self.settings(),'history':self._history},
                          indent=2,allow_nan=False)+'\n'
        path.parent.mkdir(parents=True,exist_ok=True)
        fd,temp = tempfile.mkstemp(prefix=path.name+'.',suffix='.tmp',dir=path.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as stream:
                stream.write(data);stream.flush();os.fsync(stream.fileno())
            os.replace(temp,path)
        finally:
            if os.path.exists(temp):os.unlink(temp)

    @classmethod
    def load(cls,path,clock=None):
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        if not isinstance(data,dict) or isinstance(data.get('version'),bool) or data.get('version')!=1 or not isinstance(data.get('settings'),dict):
            raise ValueError('Unsupported competition settings')
        def validate_json(value):
            if isinstance(value,float) and not math.isfinite(value):
                raise ValueError('Nonfinite competition history value')
            if isinstance(value,dict):
                for child in value.values():validate_json(child)
            elif isinstance(value,list):
                for child in value:validate_json(child)
        validate_json(data)
        history = data.get('history',[])
        if not isinstance(history,list) or len(history)>100:
            raise ValueError('Invalid competition history')
        for record in history:
            required = {'state','mode','event_title','round_title','duration','elapsed','lanes'}
            if (not isinstance(record,dict) or not required.issubset(record) or
                    record['state']!='finished' or record['mode'] not in MODES):
                raise ValueError('Invalid competition history record')
            if 'outcome' in record and record['outcome'] not in ('WINNER','DRAW','NO RESULT'):
                raise ValueError('Invalid competition history outcome')
            if record.get('winner_lane') is not None and (isinstance(record['winner_lane'],bool) or
                    not isinstance(record['winner_lane'],int) or record['winner_lane'] not in (0,1)):
                raise ValueError('Invalid competition history winner')
            _text(record['event_title'],'Historical event title')
            _text(record['round_title'],'Historical round title')
            duration = _number(record['duration'],'Historical duration')
            elapsed = _number(record['elapsed'],'Historical elapsed time')
            if not 0<duration<=86400 or not 0<=elapsed<=duration:
                raise ValueError('Invalid competition history timing')
            if 'remaining' in record and not 0<=_number(record['remaining'],'Historical remaining time')<=duration:
                raise ValueError('Invalid competition history remaining time')
            lanes = record['lanes']
            lane_count = cls._validate_lane_count(record.get('lane_count',2))
            if not isinstance(lanes,list) or len(lanes)!=lane_count:
                raise ValueError('Competition history must match its active lane count')
            for lane in lanes:
                if not isinstance(lane,dict) or not {'name','system','class','score'}.issubset(lane):
                    raise ValueError('Invalid competition history lane')
                if 'result' in lane and lane['result'] not in ('WINNER','DEFEATED','DRAW','NO RESULT'):
                    raise ValueError('Invalid competition history lane result')
                if 'active' in lane and lane['active'] is not True:
                    raise ValueError('Competition history cannot contain inactive lanes')
                for key in ('name','system','class'):
                    _text(lane[key],'Historical lane '+key)
                if 'disqualification_reason' in lane:
                    _text(lane['disqualification_reason'],'Historical disqualification reason')
                for key in ('score','current','peak','average','class_ceiling','measured_score'):
                    if lane.get(key) is not None:
                        _number(lane[key],'Historical lane '+key)
                for key in ('current_hz','peak_hz'):
                    if lane.get(key) is not None and _number(lane[key],'Historical frequency')<0:
                        raise ValueError('Historical frequency cannot be negative')
                for key in ('score_valid','disqualified','measured_score_valid'):
                    if key in lane and not isinstance(lane[key],bool):
                        raise ValueError('Invalid competition history lane flag')
            amendments=record.get('amendments',[])
            if not isinstance(amendments,list):raise ValueError('Invalid history amendments')
            for amendment in amendments:
                required={'timestamp_utc','action','lane','reason','previous'}
                if not isinstance(amendment,dict) or not required.issubset(amendment):
                    raise ValueError('Invalid history amendment record')
                stamp=_text(amendment['timestamp_utc'],'Amendment timestamp')
                try:parsed=datetime.fromisoformat(stamp)
                except ValueError:raise ValueError('Invalid amendment timestamp') from None
                if parsed.utcoffset() is None:raise ValueError('Amendment timestamp requires a timezone')
                if amendment['action'] not in ('disqualify','restore'):
                    raise ValueError('Invalid history amendment action')
                index=amendment['lane']
                if isinstance(index,bool) or not isinstance(index,int) or not 0<=index<lane_count:
                    raise ValueError('Invalid history amendment lane')
                if not _text(amendment['reason'],'Amendment reason').strip():
                    raise ValueError('History amendment requires a reason')
                previous=amendment['previous']
                if not isinstance(previous,dict) or not {'disqualified','disqualification_reason'}.issubset(previous):
                    raise ValueError('Invalid history amendment previous flags')
                if not isinstance(previous['disqualified'],bool):raise ValueError('Invalid previous DQ flag')
                _text(previous['disqualification_reason'],'Previous disqualification reason')
                if previous.get('score') is not None:_number(previous['score'],'Previous score')
                if 'score_valid' in previous and not isinstance(previous['score_valid'],bool):
                    raise ValueError('Invalid previous score validity')
        settings = data['settings']
        if set(settings)-{'mode','duration','lanes','event_title','round_title','lane_count','idle_results','round_measurement_only','countdown_enabled'}:
            raise ValueError('Unknown competition settings field')
        if 'lanes' in settings and (not isinstance(settings['lanes'],list) or len(settings['lanes'])!=2 or
                                    any(not isinstance(lane,dict) for lane in settings['lanes'])):
            raise ValueError('Invalid competition lane settings')
        result = cls(clock=clock,**settings)
        result._history = copy.deepcopy(history)
        return result
