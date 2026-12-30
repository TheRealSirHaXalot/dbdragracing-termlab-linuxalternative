# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed-scale, labelled instrument plots for the native measurement UI."""
import math
from plot_model import BAND_CENTERS,dbfs,frequency_label,scope_points

BG='#0b1118'
GRID='#203140'
INK='#91a5b8'
YELLOW='#f4ff00'
AMBER='#f0ba65'
FONT=('DejaVu Sans',8)

def axes(canvas,xlim,ylim,xticks,yticks,xunit='',yunit='',logx=False):
    canvas.delete('all')
    w,h=max(canvas.winfo_width(),80),max(canvas.winfo_height(),55)
    l,t,r,b=44,14,w-10,h-38
    def x(v):
        if logx:return l+(math.log(v/xlim[0])/math.log(xlim[1]/xlim[0]))*(r-l)
        return l+(v-xlim[0])/(xlim[1]-xlim[0])*(r-l)
    def y(v):return b-(v-ylim[0])/(ylim[1]-ylim[0])*(b-t)
    for v in xticks:
        if not xlim[0]<=v<=xlim[1]:continue
        px=x(v);canvas.create_line(px,t,px,b,fill=GRID)
        canvas.create_text(px,b+11,text=(f'{v:.3g}' if xunit=='ms' else frequency_label(v)),anchor='e' if v==xlim[1] else 'center',fill=INK,font=FONT)
    for v in yticks:
        py=y(v);canvas.create_line(l,py,r,py,fill=GRID)
        canvas.create_text(l-5,py,text=f'{v:g}',anchor='e',fill=INK,font=FONT)
    canvas.create_rectangle(l,t,r,b,outline='#364757')
    canvas.create_text(l,4,text=yunit,anchor='w',fill=INK,font=('DejaVu Sans',7))
    canvas.create_text(r,h-2,text=xunit,anchor='se',fill=INK,font=('DejaVu Sans',7))
    return x,y,(l,t,r,b)

def trace(canvas,values,x_value,x,y,bounds,color=YELLOW):
    l,t,r,b=bounds
    if not values:return
    # Peak-preserving reduction within actual plot pixels, not the whole canvas.
    width=max(2,int(r-l));points=[]
    for pixel in range(width):
        lo=pixel*len(values)//width;hi=max(lo+1,(pixel+1)*len(values)//width)
        group=values[lo:hi] or values[-1:]
        if not group:continue
        low,high=min(group),max(group)
        px=x(x_value(min(lo,len(values)-1)))
        if px<l or px>r:continue
        points.extend((px,max(t,min(b,y(low))),px,max(t,min(b,y(high)))))
    if len(points)>=4:canvas.create_line(*points,fill=color)

def scope(canvas,result,rate,zoom=1,full_scale=1,limit=1,unit='FS',base_samples=1024):
    values,span=scope_points(result['waveform'],rate,zoom,base_samples=base_samples)
    values=[v*full_scale for v in values]
    x,y,bounds=axes(canvas,(0,max(span,1e-6)),(-limit,limit),
                     [span*i/4 for i in range(5)],[-limit,0,limit],xunit='ms',yunit=unit)
    trace(canvas,values,lambda i:i/rate*1000,x,y,bounds)

def _finite(value):
    try:return value is not None and not isinstance(value,bool) and math.isfinite(value)
    except (TypeError,ValueError):return False

def _spectrum_line(canvas,values,delta,xlim,y,bounds,color,logx=False,amplitudes=False,amplitude_factor=None):
    """One peak per actual plot pixel; unavailable values never become zeros."""
    if values is None or not len(values) or not _finite(delta) or delta<=0:return False
    l,t,r,b=bounds
    segments=[];points=[]
    for px in range(int(l),int(r)):
        fraction=(px-l)/(r-l);following=min(1,(px+1-l)/(r-l))
        if logx:
            flo=xlim[0]*(xlim[1]/xlim[0])**fraction
            fhi=min(xlim[1],xlim[0]*(xlim[1]/xlim[0])**following)
        else:
            flo=xlim[0]+(xlim[1]-xlim[0])*fraction
            fhi=min(xlim[1],xlim[0]+(xlim[1]-xlim[0])*following)
        first=max(1,math.ceil(flo/delta))
        last=min(len(values)-1,(math.floor(fhi/delta) if following==1 else math.ceil(fhi/delta)-1))
        if first>last or first>=len(values):continue
        group=[value for value in values[first:last+1]
               if _finite(value) and (not amplitudes or value>=0)]
        if not group:
            if len(points)>=4:segments.append(points)
            points=[]
            continue
        value=max(group)
        level=(dbfs(value) if amplitude_factor is None else value*amplitude_factor) if amplitudes else value
        points.extend((px,max(t,min(b,y(level)))))
    if len(points)>=4:segments.append(points)
    for points in segments:canvas.create_line(*points,fill=color)
    return bool(segments)

def _compatible_hold(result,held,key):
    if not isinstance(held,dict) or key not in held or key not in result:return None
    first,second=result.get('bin_hz'),held.get('bin_hz')
    if (not _finite(first) or not _finite(second) or
            not math.isclose(first,second,rel_tol=1e-12,abs_tol=1e-12)):
        return None
    try:
        if len(result[key])!=len(held[key]):return None
    except TypeError:return None
    return held[key]

def _peak_legend(canvas,bounds):
    l,t,r,b=bounds
    canvas.create_line(r-57,t+8,r-41,t+8,fill=AMBER,width=2)
    canvas.create_text(r-3,t+8,text='Peak',anchor='e',fill=AMBER,font=FONT)

def spectrum(canvas,result,rate,pressure=False,held=None,top=0,bottom=-100,amplitude_scale='dBFS',linear_top=200,full_scale=2.5,linear_unit='mV',log_frequency=True,peak_marker=None):
    if pressure:
        estimated='levels_db_estimate' in result
        x,y,bounds=axes(canvas,(10,200),(120,170),[10,50,100,150,200],[120,130,140,150,160,170],xunit='Hz',yunit='dB SPL est.' if estimated else 'dB SPL')
        l,t,r,b=bounds
        # Only an explicit calibrated series may use this axis. Raw FFT
        # magnitudes, including held ones, never become an SPL trace here.
        levels=result.get('levels_db_estimate') if estimated else result.get('levels_db_spl')
        if levels is None:
            canvas.create_text((l+r)/2,(t+b)/2,text='Waiting for SPL data',fill=INK,font=FONT)
            return
        peak=_compatible_hold(result,held,'levels_db_spl')
        drawn=_spectrum_line(canvas,peak,result.get('bin_hz'),(10,200),y,bounds,AMBER)
        _spectrum_line(canvas,levels,result.get('spl_bin_hz',result.get('bin_hz')),(10,200),y,bounds,YELLOW)
        if drawn:_peak_legend(canvas,bounds)
        return
    linear=amplitude_scale=='Linear'
    if linear:bottom,top=0,linear_top
    amplitude_factor=full_scale/32768*1000 if linear else None
    ticks=[20,100,1000,10000,20000] if log_frequency else [20,5000,10000,15000,20000]
    x,y,bounds=axes(canvas,(20,20000),(bottom,top),ticks,[bottom+(top-bottom)*i/5 for i in range(6)],
                    xunit='Hz',yunit=linear_unit if linear else 'dBFS',logx=log_frequency)
    peak=_compatible_hold(result,held,'magnitudes')
    drawn=_spectrum_line(canvas,peak,result.get('bin_hz'),(20,20000),y,bounds,AMBER,logx=log_frequency,amplitudes=True,amplitude_factor=amplitude_factor)
    _spectrum_line(canvas,result.get('magnitudes'),result.get('bin_hz'),(20,20000),y,bounds,YELLOW,logx=log_frequency,amplitudes=True,amplitude_factor=amplitude_factor)
    if drawn:_peak_legend(canvas,bounds)
    if _finite(peak_marker) and 20<=peak_marker<=20000:
        l,t,r,b=bounds
        canvas.create_line(x(peak_marker),t,x(peak_marker),b,fill=AMBER,dash=(4,4),tags=('response-peak-marker',))

def bands(canvas,levels=None,held=None,top=0,bottom=-100,unit='dBFS'):
    # Label each displayed band with its nominal center frequency.
    canvas.delete('all')
    w,h=max(80,canvas.winfo_width()),max(70,canvas.winfo_height())
    l,t,r,b=44,16,w-9,h-54
    def y(v):return b-(v-bottom)/(top-bottom)*(b-t)
    ticks={bottom+(top-bottom)*i/5 for i in range(6)}
    if bottom<0<top:ticks.add(0)
    for value in sorted(ticks):
        py=y(value);canvas.create_line(l,py,r,py,fill=GRID)
        canvas.create_text(l-5,py,text=f'{value:g}',anchor='e',fill=INK,font=FONT)
    canvas.create_text(l,4,text=unit,anchor='w',fill=INK,font=('DejaVu Sans',7))
    step=(r-l)/30
    for i,center in enumerate(BAND_CENTERS):
        x=l+i*step
        canvas.create_rectangle(x+1,t,x+step-1,b,fill='#202300',outline='')
        level=None if levels is None or i>=len(levels) else levels[i]
        if _finite(level):
            origin=max(t,min(b,y(0))) if unit=='dB relative' else b
            endpoint=max(t,min(b,y(level)))
            canvas.create_rectangle(x+1,min(endpoint,origin),x+step-1,max(endpoint,origin),fill=YELLOW,outline='',tags=('band',))
        peak=None if held is None or i>=len(held) else held[i]
        if _finite(peak):
            py=max(t,min(b,y(peak)))
            canvas.create_line(x+1,py,x+step-1,py,fill=AMBER,width=2,tags=('band-peak',))
        canvas.create_text(x+step/2,b+5,text=frequency_label(center),anchor='e',angle=90,
                           fill=INK,font=('DejaVu Sans',7))
    canvas.create_text(r,h-2,text='Hz',anchor='se',fill=INK,font=('DejaVu Sans',7))
    if held is not None and any(_finite(value) for value in held):
        _peak_legend(canvas,(l,t,r,b))
