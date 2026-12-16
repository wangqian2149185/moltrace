import json, re, sys
num=re.compile(r'-?\d*\.?\d+(?:[eE]-?\d+)?')
def parse_tf(tf):
    a,b,c,d,e,f=1,0,0,1,0,0
    for m in re.finditer(r'(matrix|translate|scale)\(([^)]*)\)', tf or ''):
        v=[float(x) for x in num.findall(m.group(2))]
        if m.group(1)=='matrix': A=v
        elif m.group(1)=='translate': A=[1,0,0,1,v[0],v[1] if len(v)>1 else 0]
        else: A=[v[0],0,0,v[1] if len(v)>1 else v[0],0,0]
        a,b,c,d,e,f=(a*A[0]+c*A[1], b*A[0]+d*A[1], a*A[2]+c*A[3], b*A[2]+d*A[3],
                     a*A[4]+c*A[5]+e, b*A[4]+d*A[5]+f)
    return a,b,c,d,e,f
o=json.load(open('organs2.json'))
for k,v in o.items():
    xs=[];ys=[]
    for item in v['p']:
        a,b,c,d,e,f=parse_tf(item.get('tf'))
        vals=[float(x) for x in num.findall(item['d'])]
        for i in range(0,len(vals)-1,2):
            x,y=vals[i],vals[i+1]
            xs.append(a*x+c*y+e); ys.append(b*x+d*y+f)
    v['bbox']={'x':round(min(xs),2),'y':round(min(ys),2),'w':round(max(xs)-min(xs),2),'h':round(max(ys)-min(ys),2)}
t=open('proto/template.html').read()
assert '__ORGANS_JSON__' in t
out=t.replace('__ORGANS_JSON__', json.dumps(o, ensure_ascii=False, separators=(',',':')))
open('proto/index.html','w').write(out)
print('built', len(out), 'bboxes', len(o))
