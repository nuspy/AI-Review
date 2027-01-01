"""Ogni testo che una persona puo' leggere, preso dai sorgenti di comandi e pagina: per sapere se ha la sua traduzione."""
import ast
import importlib.util
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "aigit"
# ---- Python
IT=re.compile(r"[àèéìòù]|\b(il|lo|la|le|gli|di|del|della|dei|delle|che|non|per|con|una|uno|sono|nessun\w*|già|più|gia'|piu'|e'|c'e'|ogni|solo|senza|questo|questa|serve|manca\w*|file|trovat\w+|da|al|alla|nel|nella|si|ha|come|quando|dopo|prima|tutt[oiae]|anche|errore|modello|codice|problem\w|modific\w+|corre\w+)\b",re.I)
def _strings(p):
    t=ast.parse(p.read_text(encoding='utf-8')); docs=set(); par={}
    for n in ast.walk(t):
        for c in ast.iter_child_nodes(n): par[c]=n
        if isinstance(n,(ast.Module,ast.FunctionDef,ast.ClassDef,ast.AsyncFunctionDef)) and n.body and isinstance(n.body[0],ast.Expr) and isinstance(n.body[0].value,ast.Constant): docs.add(n.body[0].value)
    said=set()                                                                    # aiuti dei comandi, righe stampate, errori: testi di sicuro
    for n in ast.walk(t):
        if isinstance(n,ast.Call):
            name=getattr(n.func,'id','') or getattr(n.func,'attr','')
            said|={k.value for k in n.keywords if k.arg in ('help','metavar','description','epilog')}
            if name in ('print','fail') or name.endswith('Error'): said|=set(n.args)
    for n in ast.walk(t):
        if isinstance(n,ast.JoinedStr):
            i=0; s=''
            for v in n.values:
                if isinstance(v,ast.Constant): s+=v.value
                else: s+='{%d}'%i; i+=1
            yield n.lineno,s,n in said
        elif isinstance(n,ast.Constant) and isinstance(n.value,str) and n not in docs and not isinstance(par.get(n),ast.JoinedStr): yield n.lineno,n.value,n in said
def python_texts():
    out={}
    llm=Path(importlib.util.find_spec('llmswitch').origin).parent                       # le note dei provider e i loro errori si vedono nella pagina
    for p in [*sorted(SRC.rglob('*.py')),*(x for n in ('providers','agents','registry','errors') if (x:=llm/f'{n}.py').is_file())]:
        for line, s, sure in _strings(p):
            if len(s)>1 and (sure or IT.search(s)) and not s.startswith(('SELECT','CREATE','INSERT','UPDATE')): out.setdefault(s,[]).append(f"{p.parent.name}/{p.name}:{line}")
    return out


# ---- pagina
found = {}
TOK=re.compile(r'/\*.*?\*/|(?:(?<=\s)|^)//[^\n]*|(?<=[(,=:!&|?\[{;])\s*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[gimsuy]*|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`|\$\{|\{|\}',re.S|re.M)
def _add(s,w):
    s=re.sub(r'\s+',' ',s.replace('\\n','\n').replace('\\"','"').replace("\\'","'") if '\\n' not in s else s).strip()
    if len(s)>1 and re.search(r'[A-Za-zàèéìòù]{2}',s): found.setdefault(s,w)
def code(src,i,w,nested):
    d=0
    while True:
        m=TOK.search(src,i)
        if not m: return len(src)
        t=m[0].strip(); i=m.end()
        if t=='`': i=template(src,i,src[max(0,m.start()-4):m.start()]=='html',w)
        elif t in('{','${'): d+=1
        elif t=='}':
            if d==0 and nested: return i
            d-=1
        elif t[0] in '"\'': _add(t[1:-1],w)
def template(src,i,html,w):
    out='';n=0
    while src[i]!='`':
        if src[i]=='\\': out+=src[i:i+2]; i+=2
        elif src.startswith('${',i): out+='\1' if html else '{%d}'%n; n+=1; i=code(src,i+2,w,True)
        else: out+=src[i]; i+=1
    if html:
        for a in re.findall(r'(?:title|placeholder|aria-label|label|alt)="([^"\1]+)"',out): _add(a,w)
        for x in re.sub(r'<[^>]*>','\1',out).split('\1'): _add(x,w)
    else: _add(out,w)
    return i+1
def user(s):
    if re.search('[àèéìòù]',s): return True
    if re.fullmatch(r'[a-z][A-Za-z0-9_.\-/#:\[\]=*{}?&%,()>]*',s): return False
    if re.match(r'^(\d+(px|%)|#|/|\.|calc|repeat|minmax|var\(|aig-|\{\d\}(px|%))',s): return False
    return not re.fullmatch(r'[A-Z]+|[a-z-]+( [a-z-]+)*',s) or ' ' in s


# ---- insieme
EN=re.compile(r"\b(the|and|is|are|must|with|you|your|which|when|from|this)\b",re.I)
IT2=re.compile(r"[àèéìòù]|\b(il|lo|la|le|gli|di|del|della|dei|delle|che|non|per|con|una|sono|più|e'|c'e'|ogni|senza|nessun\w*|da|nel|nella|già|al|alla)\b",re.I)
SKIP=("aigit/lang.py",)
WORDS="critica alta media bassa aperto rinviato corretto verificata fallita verificato passa errore scartato problema problemi vero incerto modifiche segnalazioni avvio circa correzione correzioni proposta applicata rifiutata sostituita applicato modello rivederla rifiutarla avanzo righe collegata trovata trovate accettato preesistente regola altro bloccante solo mai spento bloccare rete automatico tutti nessuno disponibile installato vulnerabile pulita giorni versioni salto soddisfatto approvata eseguita confidenza bozza inviata scartata facoltativa facoltativo basso medio alto versione assente usa condivide annulla leggero".split()


def _pieces(s):
    s=s.strip()
    if '\n' in s:
        for x in s.split('\n'): yield from _pieces(x)
        return
    if not s.startswith('**'): s=re.sub(r'^[#>*\-|✔✘?•\s]+(?=\S)','',s)
    en=len(EN.findall(s))
    if len(s)>1 and re.search(r'[A-Za-zàèéìòù]{2}',re.sub(r'\{\d+\}','',s)) and not (en>1 and en>=len(IT2.findall(s))): yield s


def texts():
    """{testo: dove}"""
    out={}
    for s,where in python_texts().items():
        if not all(w.startswith(SKIP) for w in where):
            for x in _pieces(s): out.setdefault(x,where[0])
    found.clear()
    for f in ('core.js','work.js','app.js'): code((SRC/'gui'/'static'/f).read_text(encoding='utf-8'),0,f,False)
    for s,where in found.items():
        if user(s):
            for x in _pieces(s): out.setdefault(x,where)
    for p in sorted((SRC/'lenses').glob('*.md')):
        for s in re.findall(r'^name: (.+)$',p.read_text(encoding='utf-8'),re.M): out.setdefault(s,p.name)
    for w in WORDS: out.setdefault(w,'parole')
    return out
