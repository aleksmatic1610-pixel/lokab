"""Remet les traductions dans maquette/index.html. fr.txt et XX.txt : une ligne par texte ; plus.json : ajouts et corrections.
sr.json : le serbe, en cyrillique. La version latine en est tirée lettre par lettre."""
import json,os,re
SC=os.path.dirname(os.path.abspath(__file__))+'/'
P=SC+'../maquette/index.html'
def lit(l): return {int(x.split('\t',1)[0]):x.split('\t',1)[1] for x in open(SC+l+'.txt',encoding='utf-8').read().split('\n') if x.strip()}
fr=lit('fr');LG=['en','de','es','it','nl','pt','pl'];ok=[l for l in LG if os.path.exists(SC+l+'.txt')]
AV=dict(en='was {}',de='vorher {}',es='antes {}',it='prima {}',nl='was {}',pt='antes {}',pl='wcześniej {}')
plus=json.load(open(SC+'plus.json')) if os.path.exists(SC+'plus.json') else {}
T={l:lit(l) for l in ok}
lignes=[]
for n,k in fr.items():
    lignes.append([k]+[(AV[l] if k=='avant {}' else T[l][n]) if l in T else k for l in LG])
lignes=[x for x in lignes if x[0] not in plus]+[[k]+v for k,v in plus.items()]
sr=json.load(open(SC+'sr.json',encoding='utf-8'))
LAT=dict(zip('абвгдђежзијклмнопрстћуфхцчш','abvgdđežzijklmnoprstćufhcčš'));LAT.update(љ='lj',њ='nj',џ='dž');LAT.update({k.upper():v.capitalize() for k,v in list(LAT.items())})
manque=[x[0] for x in lignes if x[0] not in sr]
if manque: raise SystemExit('A traduire dans sr.json : '+' | '.join(manque))
lignes=[x+[sr[x[0]],''.join(LAT.get(c,c) for c in sr[x[0]])] for x in lignes]
js='/*DICO*/{const T=[\n'+',\n'.join(json.dumps(x,ensure_ascii=False,separators=(',',':')).replace('</','<\\/') for x in lignes)+"];\nfor(const [i,l] of ['en','de','es','it','nl','pt','pl','sr','sr-Latn'].entries())DICO[l]=Object.fromEntries(T.map(x=>[x[0],x[i+1]]))}/*FIN*/"
s=open(P,encoding='utf-8').read()
a=s.index('/*DICO*/');b=s.find('/*FIN*/');b=b+7 if b>0 else a+8
s=s[:a]+js+s[b:]
open(P,'w',encoding='utf-8').write(s)
print(ok,len(lignes),len(js))
