import sys; sys.path.insert(0,'/home/claude/test')
import main as M
from tirtha_core import evaluate_node_status
S=M.TirthaStore(export_dir="/tmp/x"); eng=S.users["engineer1"]; hh=S.users["household1"]
fails=[]
def check(c,msg): 
    if not c: fails.append(msg)
for scn in ("typical","rain","leak","contamination","fault","pressure","drift","multi","random"):
    S.enable_demo_mode(scn, 4242); S.step_demo_tick()
    st={n: evaluate_node_status(x,S.thresholds)[0] for n,x in S.nodes.items()}
    inc=[i for i in S.get_visible_incidents(eng) if i.status not in ("Resolved","Verified")]
    comp=[c for c in S.complaints if c.complaint_id.startswith("CMP-SIM")]
    print(f"{scn:13} {''.join(st.values())}  findings={len(S.get_differential_findings(eng))} alerts={len(S.alerts)} open_inc={len(inc)} sim_complaints={[c.category for c in comp]} | {S.sim_status()['detail'][:70]}")
# live start on multi
S.sim_configure("multi", 77, live=True); print("live multi:", S.sim_status()["detail"])
# real complaint notification survives ticks
c=S.submit_complaint(hh,"Leakage","Pipe dripping near meter"); S.step_demo_tick()
check(any("New Household Complaint" in n.title for n in S.notifications), "complaint notification lost after tick")
# manual toggle survives ticks
S.set_node_connected("TIRTHA_N003", False, "admin"); S.step_demo_tick(); S.step_demo_tick()
check(not S.nodes["TIRTHA_N003"].connected, "manual offline overridden")
S.set_node_connected("TIRTHA_N003", True, "admin"); S.step_demo_tick()
check(S.nodes["TIRTHA_N003"].connected or "TIRTHA_N003" in S._sim_off, "manual online failed")
# fault offline scenario takes a node offline with an incident
for seed in range(1,60):
    S.enable_demo_mode("fault", seed)
    if S._sim.event.sub=="offline":
        n=S._sim.event.node
        check(not S.nodes[n].connected, f"offline fault seed {seed} node still online")
        check(any(i.node_or_segment==n for i in S.incidents), "no offline incident"); print("offline fault ok:", seed, n); break
# sample off resets everything to 0 offline
S.apply_disconnected_state()
check(all(not x.connected for x in S.nodes.values()), "sample off didn't disconnect")
check(S.get_history_series("TIRTHA_N004","Hourly")==[], "history visible while off")
# determinism
a=M.TirthaStore(export_dir="/tmp/x"); b=M.TirthaStore(export_dir="/tmp/x")
from datetime import datetime; t=datetime(2026,12,11,9,30)
a._sim=None
import sim
A=sim.Simulator(a,9); A.configure("multi",9,now=t); B=sim.Simulator(b,9); B.configure("multi",9,now=t)
check(A.reading_values("TIRTHA_N004",t,True,True)==B.reading_values("TIRTHA_N004",t,True,True), "not deterministic")
print("FAILS:", fails or "none")
