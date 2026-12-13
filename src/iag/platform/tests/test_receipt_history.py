from types import SimpleNamespace

from iag.platform.receipt_history import receipt_stores
from iag.stellaris.execution.native_capabilities import NativeCapabilityContext, NativeCapabilityStore


class State:
    def __init__(self):self.rows={}
    def put(self, namespace, key, value):self.rows.setdefault(namespace,{})[key]=value
    def items(self, namespace):return self.rows.get(namespace,{})


def test_cold_incarnation_settles_old_receipts_without_rebinding_native_identity(tmp_path):
    state=State();service=SimpleNamespace(store=state,session_id="campaign",_observed_galaxy_uuid=lambda:"galaxy")
    context=NativeCapabilityContext(build_id="build",sdk_fingerprint="a"*64,process_id=10,
        process_start_ticks="123",world_identity=100,instance_id=7,country_id=16777218)
    old=NativeCapabilityStore(tmp_path/'old.sqlite3',context)
    key=("campaign","16777218","economy_governance")
    assert list(receipt_stores(service,[(key,old,tmp_path)]))[0][1].context==context
    # A new world may coexist with unresolved receipts from the old one. Only
    # the save reconciler receives that store; no old session is made current.
    current=NativeCapabilityStore(tmp_path/'new.sqlite3',context.model_copy(update={"process_id":20,"world_identity":200}))
    rows=list(receipt_stores(service,[(key,current,tmp_path)]))
    assert [store.context.world_identity for _,store,_ in rows]==[200,100]
    assert rows[1][1].context.process_id==10
    service._observed_galaxy_uuid=lambda:"different-galaxy"
    assert list(receipt_stores(service,[]))==[]
    service._observed_galaxy_uuid=lambda:"galaxy";service.session_id="other-session"
    assert list(receipt_stores(service,[]))==[]
