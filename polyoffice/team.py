"""Deterministic *offline* team planning. Not an LLM or semantic project manager."""
import re

ROLE_DEPARTMENTS = {
    'Manager':'Yönetim', 'Prompt Architect':'Yönetim', 'Developer':'Mühendislik',
    'QA':'Kalite', 'Critic':'Kalite', 'UX':'Mühendislik',
    'Researcher':'Araştırma', 'Observer':'Danışmanlık',
}
# Explicit Turkish/English stems: only a test fixture for team-selection behavior.
RULES = (
    ('Researcher', r'arastir|kaynak|research|benchmark|karsilastir|literatur|rapor'),
    (
        'Developer',
        r'\bkod|gelistir|verilog|systemverilog|\bsv\b|\brtl\b|fpga|asic|vivado|keccak|kyber|dilithium|pqc'
        r'|python|yazilim|uygula|modul|module|implement|\bcode\b|develop|web sitesi|html|css|\bjs\b|javascript|typescript|react|vue|svelte|frontend|dashboard'
        r'|unity|unreal|godot|roblox|luau|oyun|game|shader|dst\s+mod|mod\s+yap'
        r'|ffmpeg|otomasyon|scheduler|webhook|mcp|eklenti|plugin'
        r'|fonksiyon|function|\bsinif\b|\bclass\b|metod|method|endpoint|\bapi\b|script|refactor|duzelt|\bfix\b|veritabani|backend|\bcli\b'
        r'|[a-z0-9_/-]+\.(?:py|js|ts|tsx|jsx|cs|rs|go|java|cpp|c|h|html|css|sql|sh|v|sv|lua)\b',
    ),
    ('UX', r'arayuz|tasarim|kullanici deneyimi|\bux\b|\bui\b|cursor|frontend|web sitesi|reels|video|altyazi|afis|poster|hud|oyun'),
    ('QA', r'test|testbench|dogrula|simulat|simulasyon|hata|debug|verification|verify'),
    ('Critic', r'elestir|denet|audit|critic|guvenlik|mimari|architecture|kripto|pqc|asic'),
)

def plan_roles(prompt):
    if not isinstance(prompt,str) or not 0<len(prompt.strip()) or len(prompt)>8192:
        raise ValueError('Görev 1–8192 karakter olmalı.')
    text=prompt.lower().replace('i\u0307','i').translate(str.maketrans('çğıöşü','cgiosu'))
    matched=[role for role,pattern in RULES if re.search(pattern,text)]
    # For software work, include independent verification even if not explicitly requested.
    if 'Developer' in matched and 'QA' not in matched:matched.append('QA')
    if len(matched)>=3 or len(prompt)>600:prefix=['Prompt Architect','Manager']
    else:prefix=['Manager']
    ordered=[role for role,_ in RULES if role in matched]
    return tuple(prefix+ordered)

# Deliberately small allowlist of known role-specific names. An imported name is
# not sufficient: DemoOffice also checks user approval, digest and version pins.
ROLE_SKILLS = {
    'Manager': ('project-manager',), 'Prompt Architect': ('prompt-architect',),
    'Developer': ('implementation-engineer',), 'QA': ('qa-bug-hunter',),
    'Critic': ('critical-reviewer',), 'UX': ('user-experience-review',),
    'Researcher': ('technical-researcher',),
}


def suggested_skill_names(role, prompt):
    text=prompt.lower().replace('i\u0307','i').translate(str.maketrans('çğıöşü','cgiosu'))
    names=list(ROLE_SKILLS.get(role,()))
    if role=='Manager':
        for name,pattern in (('community-operations',r'topluluk|community'),('event-operations',r'etkinlik|seminer|konferans'),('education-operations',r'egitim|ders|atolye'),('community-comms',r'duyuru|linkedin|afis')):
            if re.search(pattern,text):names.append(name)
    if role in ('Developer','QA') and re.search(r'fpga|verilog|\brtl\b|vivado',text):names.append('rtl-designer' if role=='Developer' else 'testbench-engineer')
    if role=='Researcher' and re.search(r'sponsor|is birligi|yarism|teknofest|tubitak',text):names.append('partnerships-research')
    return tuple(names[:3])
