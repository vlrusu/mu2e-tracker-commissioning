"""Validate note edits; contains no credentials, network or hardware operations."""
import re


def validate_note_update(arguments, synthetic=False):
    fields={'mnid','expected_version','plot_label','note','state','source'}
    if not isinstance(arguments,dict) or set(arguments)!=fields:
        raise ValueError('Specify exactly MNID, loaded revision, plot label, note, state and source')
    result=dict(arguments)
    mnid=result['mnid']
    if not isinstance(mnid,str):raise ValueError('MNID must be text')
    if synthetic:
        if not re.fullmatch(r'SIM\d{3}',mnid) or int(mnid[3:])>215:
            raise ValueError('Synthetic notes use SIM000..SIM215; real panel writes are disabled')
    else:
        match=re.fullmatch(r'(?:MN)?(\d{1,3})',mnid.strip(),re.IGNORECASE)
        if not match or not 1<=int(match[1])<=999:raise ValueError('Enter an MNID between 1 and 999')
        result['mnid']=str(int(match[1]))
    if type(result['expected_version']) is not int or result['expected_version'] < -1:
        raise ValueError('A valid loaded panel revision is required')
    for field,maximum in (('plot_label',500),('note',50000),('source',5000)):
        value=result[field]
        if not isinstance(value,str) or len(value)>maximum or (field!='plot_label' and not value.strip()):
            raise ValueError('Invalid or overlong '+field)
    if result['state'] not in ('reported','confirmed','resolved','unknown'):
        raise ValueError('Invalid panel status')
    result['plot_label']=result['plot_label'].strip()
    result['source']=result['source'].strip()
    return result
