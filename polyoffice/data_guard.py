"""Conservative credential-pattern guard, NOT a DLP or privacy guarantee."""
import base64
import binascii
import re

PATTERNS=(
    r'-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----',
    r'sk-(?:proj-|svcacct-|ant-)?[A-Za-z0-9_-]{20,}\b',
    r'gh[pousr]_[A-Za-z0-9]{20,}\b',
    r'github_pat_[A-Za-z0-9_]{20,}\b',
    r'(?:AKIA|ASIA)[A-Z0-9]{16}\b',
    r'eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b',
    r'-----BEGIN PGP PRIVATE KEY BLOCK-----',
    r'AIza[A-Za-z0-9_-]{35}',
    r'xox[baprs]-[A-Za-z0-9-]{16,}',
    r'(?:rk|sk)_live_[A-Za-z0-9]{16,}',
    r'(?i:\b(?:Proxy-)?Authorization)[ \t]*:[ \t]*(?i:Basic)[ \t]+[A-Za-z0-9+/=]+',
    r'(?i:https?://)[^/\s:@]+:[^/\s@]+@',
    r'(?i:(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|amqps?)://)[^/\s:@]+:[^/\s@]+@',
    r'(?i:\bBearer)[ \t]+[A-Za-z0-9._~+/=-]{24,}',
    r'GOCSPX-[A-Za-z0-9_-]{20,}\b',
    r'hf_[A-Za-z0-9]{24,}\b',
    r'glpat-[A-Za-z0-9_-]{20,}\b',
    r'npm_[A-Za-z0-9]{30,}\b',
    r'pypi-AgEI[A-Za-z0-9_-]{30,}\b',
    r'SG\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\b',
)
CHECKS=tuple(re.compile(p) for p in PATTERNS)
_BASIC = re.compile(r'(?i:\bBasic)[ \t]+([A-Za-z0-9+/]+={0,2})(?![A-Za-z0-9+/=])')


def _basic_credentials(text):
    # Outside an Authorization header, ordinary English words are not enough.
    # Accept both padded and unpadded Base64 and detect user:password bytes.
    for match in _BASIC.finditer(text):
        token = match.group(1)
        try:
            padded = token if '=' in token else token + '=' * (-len(token) % 4)
            decoded = base64.b64decode(padded, validate=True)
        except (ValueError, binascii.Error):
            continue
        if b':' in decoded:
            # RFC 7617 credentials may be non-UTF-8; control bytes are invalid.
            if all(b >= 32 and b != 127 for b in decoded):
                return True
    return False


def reject_credentials(text):
    if any(p.search(text) for p in CHECKS) or _basic_credentials(text):raise ValueError('Olası kimlik bilgisi: bu işlem reddedildi. İçeriği ve önceki kayıtları kontrol et.')
