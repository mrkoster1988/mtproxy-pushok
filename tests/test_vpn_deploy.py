"""Mini App deployment decisions use the existing signed, role-scoped bridge."""
import json
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'api'))
from app import vpn_fleet as fleet

JOB=str(UUID(int=10))
RID=str(UUID(int=11))
IP='8.8.4.4'
PAYLOAD={'id':JOB,'version':1,'confirm_ip':IP}
ROW={'id':JOB,'ip':IP,'version':1,'name':'New VPS','location':'Test','capacity':100,
     'image':'ghcr.io/wgdashboard/wgdashboard@sha256:'+'a'*64,
     'caddy_image':'docker.io/library/caddy@sha256:'+'b'*64,
     'created':1,'updated':2,'decision':'pending','stage':None}
SNAPSHOT={'nodes':[],'operations':[],'policy':{'enabled':False,'version':1}}

class DeployMiniApp(TestCase):
    def test_projection_excludes_every_unrecognized_field(self):
        row={**ROW,'token':'never-export','fingerprint':'never-export',
             'ssh_key':'never-export','commands':['never-export']}
        for developer in (True,False):
            out=fleet.project('snapshot',{**SNAPSHOT,'deploy_jobs':[row]},developer)
            self.assertEqual(out['deploy_jobs'],[ROW])
            self.assertNotIn('never-export',json.dumps(out))
        self.assertNotIn('deploy_jobs',fleet.project('snapshot',SNAPSHOT,True))
        for bad in ([row,row], [{'id':'bad'}], None, [{**row,'stage':'fake'}],
                    [{**row,'image':'latest'}], [{**row,'ip':'127.0.0.1'}],
                    [{**row,'version':True}], [{**row,'decision':'pending','stage':'running'}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fleet.project('snapshot',{**SNAPSHOT,'deploy_jobs':bad},True)

    def test_approval_receipt_must_match_target_and_decision(self):
        good={**ROW,'version':2,'decision':'approved'}
        self.assertEqual(fleet.project('deploy_approve',{'job':good},True,PAYLOAD),{'job':good})
        for row in ({**good,'id':str(UUID(int=12))},{**good,'ip':'1.1.1.1'},
                    {**good,'decision':'rejected'},{**good,'version':1}):
            with self.assertRaises(ValueError):
                fleet.project('deploy_approve',{'job':row},True,PAYLOAD)
        with self.assertRaises(ValueError):
            fleet.project('deploy_approve',{'job':good},False,PAYLOAD)

    def test_owner_only_and_strict_confirmation(self):
        user={'id':UUID(int=1),'role':'admin'}
        app=FastAPI()
        app.include_router(fleet.router_for(lambda:user))
        client=TestClient(app)
        path='/api/v1/vpn/fleet/deploy_approve'
        with patch.object(fleet,'relay',return_value={'ok':True}) as relay:
            self.assertEqual(client.post(path,json={'request_id':RID,'payload':PAYLOAD}).status_code,403)
            user['is_owner']=True
            for bad in ({**PAYLOAD,'ssh_key':'secret'},{**PAYLOAD,'version':True},
                        {**PAYLOAD,'confirm_ip':'127.0.0.1'},{**PAYLOAD,'id':'bad'}):
                reply=client.post(path,json={'request_id':RID,'payload':bad})
                self.assertEqual(reply.status_code,422)
                self.assertNotIn('secret',reply.text)
            relay.assert_not_called()
            self.assertEqual(client.post(path,json={'request_id':RID,'payload':PAYLOAD}).status_code,200)
            relay.assert_called_once_with('deploy_approve',user,PAYLOAD,UUID(RID))

    def test_legacy_shop_requires_upgrade_before_write(self):
        user={'id':UUID(int=1),'is_owner':True}
        with patch.object(fleet,'_relay',return_value=JSONResponse(SNAPSHOT)) as relay:
            with self.assertRaises(HTTPException) as exc:
                fleet.relay('deploy_approve',user,PAYLOAD,UUID(RID))
            self.assertEqual(exc.exception.detail,'deploy_upgrade_required')
            relay.assert_called_once_with('snapshot',user)
        with patch.object(fleet,'_relay',side_effect=[
            JSONResponse({**SNAPSHOT,'deploy_jobs':[ROW]}),JSONResponse({'ok':True})]) as relay:
            fleet.relay('deploy_approve',user,PAYLOAD,UUID(RID))
            self.assertEqual(relay.call_count,2)
            relay.assert_called_with('deploy_approve',user,PAYLOAD,UUID(RID))


    def test_admission_projection_and_receipt_do_not_grant_readiness(self):
        proof={'server_id':'node-1','server_version':2,'routing_version':1,'ready':True,'blockers':[]}
        final={**ROW,'decision':'approved','stage':'awaiting_independent_traffic_acceptance','version':3,
               'admission':{**proof,'secret':'never-export'}}
        out=fleet.project('snapshot',{**SNAPSHOT,'deploy_jobs':[final]},True)
        self.assertEqual(out['deploy_jobs'][0]['admission'],proof)
        self.assertNotIn('never-export',json.dumps(out))
        request={**PAYLOAD,'version':3,'server_version':2,'routing_version':1}
        self.assertEqual(fleet.payload_for('deploy_admit',request),request)
        receipt={**ROW,'decision':'approved','stage':'admitted','version':4}
        self.assertEqual(fleet.project('deploy_admit',{'job':receipt},True,request),{'job':receipt})
        with self.assertRaises(ValueError):
            fleet.project('deploy_admit',{'job':{**receipt,'stage':None}},True,request)
        with self.assertRaises(HTTPException):
            fleet.payload_for('deploy_admit',{**request,'traffic_verified':True})
        for bad in ({**proof,'ready':True,'blockers':['probe_stale']},
                    {**proof,'routing_version':0},{**proof,'blockers':['unknown']}):
            with self.assertRaises(ValueError):
                fleet.project('snapshot',{**SNAPSHOT,'deploy_jobs':[{**final,'admission':bad}]},True)
