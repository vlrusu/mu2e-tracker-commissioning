"""Schema discovery and validated analytic SELECTs over the existing HV archive."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import uuid

TABLES={'trk_channel','trk_value'}
FUNCTIONS=set('''count min max sum avg stddev stddev_pop stddev_samp variance var_pop
var_samp percentile_cont percentile_disc mode abs round floor ceil ceiling sqrt
power exp ln log sign greatest least coalesce nullif date_part date_trunc extract
to_timestamp to_char now age isfinite lag lead first_value last_value nth_value
row_number rank dense_rank percent_rank cume_dist ntile width_bucket
bool_and bool_or every array_agg json_agg jsonb_agg json_build_object
jsonb_build_object json_object_agg jsonb_object_agg string_agg concat concat_ws
lower upper length substring replace trim btrim ltrim rtrim split_part
generate_series unnest cardinality array_length'''.split())
TYPES=set('''bool boolean int2 int4 int8 smallint integer bigint float4 float8 real
double precision numeric decimal text varchar bpchar char date time timetz
timestamp timestamptz interval json jsonb'''.split())
OPERATORS=set('= <> != < <= > >= + - * / % ^ || ~~ !~~ ~~* !~~* -> ->> #> #>> @> <@ ? ?| ?& & | # << >> ~'.split())
NODES=set('''SelectStmt ResTarget ColumnRef A_Const String Integer Float Boolean
BitString A_Star A_Expr BoolExpr NullTest BooleanTest FuncCall WindowDef SortBy TypeCast
TypeName RangeVar Alias JoinExpr RangeSubselect SubLink CaseExpr CaseWhen
CoalesceExpr MinMaxExpr A_ArrayExpr A_Indirection A_Indices GroupingSet RowExpr'''.split())


def validate_select(sql):
    if not isinstance(sql,str) or not sql.strip() or len(sql)>32000:
        raise ValueError('Provide one analytic SELECT of at most 32000 characters')
    try:
        from pglast import parse_sql
        from pglast.stream import RawStream
        parsed=parse_sql(sql)
    except ImportError:
        raise RuntimeError('Install the app requirements to enable the PostgreSQL parser') from None
    except Exception:
        raise ValueError('SQL could not be parsed as PostgreSQL') from None
    if len(parsed)!=1 or type(parsed[0].stmt).__name__!='SelectStmt':
        raise ValueError('Only one SELECT statement is allowed')
    def names(nodes):return [x['sval'] for x in nodes or ()]
    def operator(nodes):
        parts=names(nodes)
        if parts and not ((len(parts)==1 or (len(parts)==2 and parts[0]=='pg_catalog')) and parts[-1] in OPERATORS):
            raise ValueError('Only built-in analytic operators are allowed')
    def walk(value,scope):
        if isinstance(value,(tuple,list)):
            for child in value:walk(child,scope)
            return
        if not isinstance(value,dict) or '@' not in value:return
        kind=value['@']
        if kind not in NODES:raise ValueError('SQL construct is not allowed: '+kind)
        if kind=='SelectStmt':
            if value.get('intoClause') or value.get('lockingClause'):
                raise ValueError('SELECT INTO and row locks are not allowed')
            with_clause=value.get('withClause')
            local=set(scope)
            if with_clause:
                if with_clause.get('recursive'):raise ValueError('Recursive CTEs are not enabled')
                for cte in with_clause.get('ctes') or ():
                    # CTE visibility is lexical and ordered, not a global name list.
                    if cte.get('search_clause') or cte.get('cycle_clause'):
                        raise ValueError('CTE search/cycle clauses are not enabled')
                    walk(cte['ctequery'],local)
                    local.add(cte['ctename'])
            for key,child in value.items():
                if key!='withClause':walk(child,local)
            return
        if kind=='RangeVar':
            table=value['relname'];schema=value.get('schemaname')
            if value.get('catalogname') or not ((schema is None and table in scope) or (schema=='public' and table in TABLES)):
                raise ValueError('Read only public.trk_channel/public.trk_value or in-scope CTEs; qualify table names')
        elif kind=='FuncCall':
            parts=names(value['funcname'])
            if not parts or parts[-1] not in FUNCTIONS or not (len(parts)==1 or (len(parts)==2 and parts[0]=='pg_catalog')):
                raise ValueError('Function is outside the approved analytic function set')
        elif kind=='TypeName':
            parts=names(value.get('names'))
            if not parts or parts[-1] not in TYPES or not (len(parts)==1 or (len(parts)==2 and parts[0]=='pg_catalog')):
                raise ValueError('Only built-in numeric/text/date/JSON casts are allowed')
        elif kind=='A_Expr':
            expression=value.get('kind',{}).get('name')
            if expression not in ('AEXPR_BETWEEN','AEXPR_NOT_BETWEEN','AEXPR_BETWEEN_SYM','AEXPR_NOT_BETWEEN_SYM'):
                operator(value.get('name'))
        elif kind=='SortBy':operator(value.get('useOp'))
        for child in value.values():walk(child,scope)
    walk(parsed[0].stmt(),set())
    return RawStream()(parsed[0].stmt)


SQL_READER=r'''
import os,json,datetime,decimal,math,psycopg2
os.environ.update(PGHOST='mu2e-dcs-01.fnal.gov',PGPORT='5434',PGDATABASE='dcs_archive',
 PGUSER='dcs_writer',PGPASSFILE='/etc/mu2e-tracker-lvhv-tools/postgres.pgpass')
def clean(value):
 if isinstance(value,(datetime.datetime,datetime.date,datetime.time)):return value.isoformat()
 if isinstance(value,decimal.Decimal):return str(value)
 if isinstance(value,float) and not math.isfinite(value):return None
 if isinstance(value,(tuple,list)):return [clean(v) for v in value]
 if isinstance(value,dict):return {k:clean(v) for k,v in value.items()}
 return value
try:
 c=psycopg2.connect(connect_timeout=7,options='-c default_transaction_read_only=on -c statement_timeout=30000 -c lock_timeout=2000 -c timezone=UTC -c search_path=pg_catalog')
 c.set_session(readonly=True)
 try:
  with c:
   with c.cursor() as q:
    q.execute('SHOW transaction_read_only')
    if q.fetchone()[0]!='on':raise ValueError('Read-only transaction required')
    if args['mode']=='schema':
     q.execute("SELECT table_name,column_name,data_type,is_nullable FROM information_schema.columns WHERE table_schema='public' AND table_name IN ('trk_channel','trk_value') ORDER BY table_name,ordinal_position")
     columns=q.fetchall()
     q.execute("SELECT tablename,indexdef FROM pg_catalog.pg_indexes WHERE schemaname='public' AND tablename IN ('trk_channel','trk_value') ORDER BY tablename,indexname")
     indexes=q.fetchall()
     q.execute("SELECT quantity,unit,count(*) FROM public.trk_channel GROUP BY quantity,unit ORDER BY quantity,unit")
     print(json.dumps(dict(transaction_read_only='on',columns=columns,indexes=indexes,quantities=q.fetchall())))
    else:
     # Input has been parsed, walked and canonically serialized by pglast.
     q.execute('SELECT * FROM ('+args['sql'].replace('%','%%')+') AS mu2e_analysis LIMIT %s',(args['max_rows']+1,))
     names=[d.name for d in q.description]
     rows=clean(q.fetchmany(args['max_rows']+1))
     truncated=len(rows)>args['max_rows']
     rows=rows[:args['max_rows']]
     payload=json.dumps(dict(transaction_read_only='on',columns=names,rows=rows,truncated=truncated),allow_nan=False)
     if len(payload)>50000000:raise ValueError('Result exceeds byte limit')
     print(payload)
 finally:c.close()
except Exception as error:
 code=getattr(error,'pgcode',None)
 print(json.dumps({'error':'Read-only archive query failed or exceeded limits'+(' (SQLSTATE '+code+')' if code else '')+'. Check schema and narrow the query.'}))
'''


def describe_archive(sources):
    result=sources._archive_query({'mode':'schema'},reader=SQL_READER)
    if result.get('transaction_read_only')!='on':raise ValueError('Read-only transaction was not verified')
    result.update(checked_at=dt.datetime.now(dt.timezone.utc).isoformat(),
        archive_source='mu2e-dcs-01.fnal.gov:5434/dcs_archive',
        allowed_functions=sorted(FUNCTIONS),
        guidance='Use query_archive_sql with one SELECT over explicitly qualified public.trk_channel/public.trk_value. '
        'CTEs, joins, aggregates and window functions are supported. Use channel_id and explicit time bounds for chunk pruning. '
        'Units and quantities come from metadata, not assumptions. No MIDAS/ODB. Schema discovery is read-only.')
    return result


def query_archive(sources,sql,max_rows):
    normalized=validate_select(sql)
    if type(max_rows) is not int or not 1<=max_rows<=200000:
        raise ValueError('max_rows must be an integer between 1 and 200000')
    result=sources._archive_query(dict(mode='query',sql=normalized,max_rows=max_rows),reader=SQL_READER)
    if result.get('transaction_read_only')!='on':raise ValueError('Read-only transaction was not verified')
    rows=result['rows']
    checked=dt.datetime.now(dt.timezone.utc).isoformat()
    folder=Path(__file__).resolve().parent/'audit'/'archive-sql'
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/('query-'+uuid.uuid4().hex+'.json')
    payload=dict(**result,sql=normalized,checked_at=checked,
        archive_source='mu2e-dcs-01.fnal.gov:5434/dcs_archive',
        row_count=len(rows),sql_sha256=hashlib.sha256(normalized.encode()).hexdigest())
    with path.open('x') as output:json.dump(payload,output,allow_nan=False)
    return dict(**{k:v for k,v in payload.items() if k!='rows'},sample_rows=rows[:20],
        sample_rows_omitted=len(rows)>20,full_readings_file=str(path),
        guidance='The full returned dataset is saved locally for analysis with built-in file/shell tools. '
        'If truncated is true, this is incomplete; narrow/page the query or aggregate in SQL before drawing conclusions. '
        'A sample preview is not the full result. Numeric Decimal fields are strings to preserve precision.')
