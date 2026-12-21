import sys, collections; sys.path.insert(0,'/home/claude/test')
import main as M
from datetime import datetime, timedelta
from tirtha_core import evaluate_node_status, SensorReading
import sim
store=M.TirthaStore(export_dir="/tmp/x")
now=datetime.now()
print(f"{'scenario':14} normal  warn  crit  offln | now: seeds with any non-normal | distinct 'now' pictures")
for scn in list(sim.SCENARIOS):
    tot=collections.Counter(); nowbad=0; pics=set(); kinds=collections.Counter()
    for seed in range(1,21):
        S=sim.Simulator(store, seed); S.configure(scn, seed, now=now); kinds[S.resolved_kind]+=1
        for k in range(72):  # last 6 h, 5-min steps
            ts=now-timedelta(minutes=5*k); pic=[]
            for nid,node in store.nodes.items():
                if S.is_offline(nid, ts.timestamp()): st="Offline"
                else:
                    ph,ntu,tmp,fl=S.reading_values(nid,ts,True,True)
                    node2=type(node)(**{**node.__dict__}); node2.connected=True
                    node2.current_reading=SensorReading(nid,ts,ph,ntu,tmp,fl,"online")
                    st=evaluate_node_status(node2, store.thresholds)
                tot[st]+=1; pic.append(st[0])
            if k==0:
                pics.add("".join(pic)); nowbad+= any(c!="N" for c in pic)
    n=sum(tot.values())
    print(f"{scn:14} {100*tot['Normal']/n:5.1f}% {100*tot['Warning']/n:5.1f}% {100*tot['Critical']/n:5.1f}% {100*tot['Offline']/n:5.1f}% | {nowbad:2}/20 | {len(pics)}"
          + (f"  kinds={dict(kinds)}" if scn=="random" else ""))
