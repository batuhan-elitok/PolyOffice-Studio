"""Independent bounded evaluator for simple pure integer Python functions.

Never imports, compiles, evals or executes candidate Python. Not a general
sandbox, not equivalent to Python for unsupported constructs. A narrow
functional check for arithmetic pilots only, with user-supplied cases.
"""
import ast
import operator

LIMIT=(1<<63)-1
BIN={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.FloorDiv:operator.floordiv,ast.Mod:operator.mod,
     ast.BitAnd:operator.and_,ast.BitOr:operator.or_,ast.BitXor:operator.xor}
UNARY={ast.UAdd:operator.pos,ast.USub:operator.neg,ast.Invert:operator.invert}
CMP={ast.Eq:operator.eq,ast.NotEq:operator.ne,ast.Lt:operator.lt,ast.LtE:operator.le,ast.Gt:operator.gt,ast.GtE:operator.ge}


def integer(n):
    if type(n) is not int or not -LIMIT<=n<=LIMIT:raise ValueError('Yalnız sınırlı tamsayı değerleri desteklenir.')
    return n


def validate(node,names,depth=0):
    if depth>32:raise ValueError('İfade çok derin.')
    if isinstance(node,ast.Constant):integer(node.value)
    elif isinstance(node,ast.Name) and node.id in names and isinstance(node.ctx,ast.Load):pass
    elif isinstance(node,ast.BinOp) and type(node.op) in BIN:
        validate(node.left,names,depth+1);validate(node.right,names,depth+1)
    elif isinstance(node,ast.UnaryOp) and type(node.op) in UNARY:validate(node.operand,names,depth+1)
    elif isinstance(node,ast.IfExp) and isinstance(node.test,ast.Compare) and len(node.test.ops)==1 and type(node.test.ops[0]) in CMP:
        validate(node.test.left,names,depth+1);validate(node.test.comparators[0],names,depth+1)
        validate(node.body,names,depth+1);validate(node.orelse,names,depth+1)
    else:raise ValueError('Desteklenmeyen ifade; aday Python çalıştırılmadı.')


def evaluate(node,env):
    if isinstance(node,ast.Constant):return node.value
    if isinstance(node,ast.Name):return env[node.id]
    if isinstance(node,ast.BinOp):return integer(BIN[type(node.op)](evaluate(node.left,env),evaluate(node.right,env)))
    if isinstance(node,ast.UnaryOp):return integer(UNARY[type(node.op)](evaluate(node.operand,env)))
    if isinstance(node,ast.IfExp):
        c=node.test
        return evaluate(node.body if CMP[type(c.ops[0])](evaluate(c.left,env),evaluate(c.comparators[0],env)) else node.orelse,env)
    raise ValueError('Desteklenmeyen ifade.')


def run_cases(text,function,cases):
    if not isinstance(text,str) or len(text.encode('utf-8'))>6000:raise ValueError('Aday boyutu geçersiz.')
    if not isinstance(function,str) or not function.isidentifier() or not isinstance(cases,list) or not 1<=len(cases)<=32:
        raise ValueError('Fonksiyon ve 1–32 bağımsız örnek gerekli.')
    try:tree=ast.parse(text)
    except (SyntaxError,RecursionError):raise ValueError('Aday AST okunamadı.') from None
    # Whole module must match the safe subset: do not ignore side effects.
    if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef):raise ValueError('Tek saf fonksiyon gerekli; başka modül ifadeleri desteklenmez.')
    f=tree.body[0];a=f.args
    if f.name!=function or f.decorator_list or f.returns or getattr(f,'type_params',[]) or a.posonlyargs or a.kwonlyargs or a.vararg or a.kwarg or a.defaults or any(x.annotation for x in a.args) or len(f.body)!=1 or not isinstance(f.body[0],ast.Return) or f.body[0].value is None:
        raise ValueError('Yalnız def f(a,b): return ifade biçimi desteklenir.')
    names=[x.arg for x in a.args]
    if len(names)>8 or len(set(names))!=len(names):raise ValueError('Parametre sınırı aşıldı.')
    expr=f.body[0].value;validate(expr,set(names))
    for c in cases:
        if not isinstance(c,dict) or set(c)!={'args','expected'} or not isinstance(c['args'],list) or len(c['args'])!=len(names):raise ValueError('Örnek biçimi geçersiz.')
        integer(c['expected'])
        for n in c['args']:integer(n)
    rows=[]
    for c in cases:
        try:
            actual=evaluate(expr,dict(zip(names,c['args'])))
            rows.append({'ok':actual==c['expected'],'actual':actual,'expected':c['expected']})
        except (ArithmeticError,ValueError):rows.append({'ok':False,'error':'arithmetic_or_bound','expected':c['expected']})
    return {'kind':'bounded_integer_ast_cases','passed':sum(r['ok'] for r in rows),'total':len(rows),'ok':all(r['ok'] for r in rows),'cases':rows,
            'note':'Sınırlı saf tamsayı fonksiyonu değerlendirildi; genel Python veya terminal çalıştırılmadı.'}
