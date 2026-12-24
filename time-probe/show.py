import json,glob,collections,sys
for f in glob.glob(sys.argv[1]+'/*.json'):
    d=json.load(open(f)); tot=collections.defaultdict(lambda:[0,0,0]); w=0
    for t in d['tests']:
        w+=t['wall']
        for k,v in t['parts'].items():
            for i in range(3): tot[k][i]+=v[i]
    tot['rest'][1]=w-sum(v[1] for v in tot.values())
    print(d['process'],round(d['peak']/2**30,2),'GiB wall',round(w,1),'between',round(sum(t['between'] for t in d['tests']),1),'gc between',sum(t['between_gc'][1] for t in d['tests']))
    for k,v in sorted(tot.items(),key=lambda x:-x[1][1]): print('  ',k,[round(x,2) for x in v])
    for t in sorted(d['tests'],key=lambda t:-t['wall'])[:int(sys.argv[2])]:
        print(t['test'],t['wall'],{k:v[:2] for k,v in t['parts'].items() if v[1]>.05}); [print('   ',s) for s in t.get('stacks',[])[:5]]
