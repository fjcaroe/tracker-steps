"""Restore unchanged original column constraints in the first, private prototype of the receipt detail provider."""
from collections import defaultdict
import json
import sys

import psycopg2
from psycopg2 import sql

from check_cerro_receipt_form_catalogue import CANDIDATE, SOURCE, fingerprint

COLUMNS={
    'quality_alert':{'team_id'},
    'quality_check':{'measure_on','team_id','test_type_id'},
    'quality_point':{'measure_frequency_type','measure_on','team_id','test_report_type','test_type_id'},
    'step_dispatch_guide':{'carrier_id','destination_address','external_folio','origin_address','partner_id','state','truck_plate'},
    'step_harvest_container_work_order':{'activity_account_id','center_account_id','date','operation','product_id','quantity',
                                        'season_account_id','state','warehouse_id','work_plan_id'},
}
TABLES=set(COLUMNS)
SQL="""SELECT t.relname,a.attname,a.attnotnull,format_type(a.atttypid,a.atttypmod),f.id,f.required
       FROM pg_attribute a JOIN pg_class t ON t.oid=a.attrelid JOIN ir_model_fields f
       ON replace(f.model,'.','_')=t.relname AND f.name=a.attname
       WHERE t.relnamespace='public'::regnamespace AND t.relname=ANY(%s) AND a.attnum>0 AND NOT a.attisdropped"""


def run(apply):
    opts=dict(user='postgres',port=55443,host='/dev/shm/steps-cerro-u46/socket')
    with psycopg2.connect(dbname=SOURCE,**opts) as before,psycopg2.connect(dbname=CANDIDATE,**opts) as after:
        before.set_session(isolation_level='REPEATABLE READ',readonly=True)
        with before.cursor() as src,after.cursor() as dst:
            for cr in (src,dst):
                cr.execute('SET LOCAL search_path=pg_catalog,public')
            dst.execute('SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid()')
            assert dst.fetchone()==(0,)
            for table in sorted(TABLES):
                dst.execute(sql.SQL('LOCK TABLE {} IN ACCESS EXCLUSIVE MODE').format(sql.Identifier(table)))
                assert fingerprint(src,table)==fingerprint(dst,table),table
            src.execute(SQL,(sorted(TABLES),))
            dst.execute(SQL,(sorted(TABLES),))
            original={(t,k):(nn,typ,field,required) for t,k,nn,typ,field,required in src.fetchall()}
            received={(t,k):(nn,typ,field,required) for t,k,nn,typ,field,required in dst.fetchall()}
            assert original.keys()==received.keys()
            changes=defaultdict(list)
            for (table,key),value in original.items():
                current=received[table,key]
                if value!=current:
                    assert value[0] and not current[0] and value[-1] and value[1:]==current[1:],(table,key)
                    changes[table].append(key)
            if changes:
                assert {k:set(v) for k,v in changes.items()}==COLUMNS,dict(changes)
                for table,keys in changes.items():
                    for key in keys:
                        dst.execute(sql.SQL('SELECT count(*) FROM {} WHERE {} IS NULL').format(sql.Identifier(table),sql.Identifier(key)))
                        assert dst.fetchone()==(0,)
                        if apply:
                            dst.execute(sql.SQL('ALTER TABLE {} ALTER COLUMN {} SET NOT NULL').format(sql.Identifier(table),sql.Identifier(key)))
            return {k:sorted(v) for k,v in changes.items()}


if __name__=='__main__':
    assert sys.argv[1:] in ([],['--restore'])
    print(json.dumps(run(bool(sys.argv[1:])),sort_keys=True))
