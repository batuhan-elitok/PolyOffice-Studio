"""Pure layout for the office. Coordinates are independent of Tk and testable.

The primary manager (first active Manager, as in team selection) owns the central
bus. Spare executive roles are shown separately rather than inventing reporting
relationships. Every connected worker has an explicit top input port.
"""
from dataclasses import dataclass


@dataclass
class Layout:
    width: int
    height: int
    cards: list
    headings: list
    edges: list
    junctions: list
    ports: list
    primary: str | None


def layout(agents, width, height=0, scale=1.0):
    px = lambda n: max(1, round(n * scale))
    w = max(px(220), int(width))
    center = w / 2
    pad, corridor = px(12), px(34)
    cw = min(px(226), (w - 2 * pad - corridor) / 2)
    ch = px(68)
    cards, headings, edges, junctions, ports = [], [], [], [], []
    y = px(11)
    groups = {role: [a for a in agents if a['role'] == role] for role in ('Prompt Architect', 'Manager', 'Observer')}
    primary = groups['Manager'][0] if groups['Manager'] else None
    prompt = groups['Prompt Architect'][0] if groups['Prompt Architect'] else None

    def heading(title):
        nonlocal y
        headings.append((pad, y, title))
        y += px(19)

    def card(agent, x, width=cw):
        box = (x, y, x + width, y + ch)
        cards.append((agent, box))
        return box

    def mid(box):
        return (box[0] + box[2]) / 2

    def centered(agent):
        nonlocal y
        width = min(px(244), w - 2 * pad)
        box = card(agent, center - width/2, width)
        y += ch + px(14)
        return box

    pbox = mbox = None
    if prompt:
        heading('01  İSTEK'); pbox = centered(prompt)
    if primary:
        heading('02  YÖNETİM'); mbox = centered(primary)
    if pbox and mbox:
        edges.append((center, pbox[3], center, mbox[1]))
        ports.extend([(center,pbox[3]), (center,mbox[1])])

    workers = [a for a in agents if a['role'] not in groups]
    last_bus = None
    row_count = 0
    for department in sorted({a['department'] for a in workers}):
        heading(department.upper())
        items = [a for a in workers if a['department'] == department]
        for i in range(0, len(items), 2):
            row = items[i:i+2]
            # Keep the center corridor empty even for an odd/single member.
            slots = (-1, 1) if len(row) == 2 else ((-1,) if row_count % 2 == 0 else (1,))
            bus = y + px(3)
            y += px(12)
            for a, side in zip(row, slots):
                x = center - corridor/2 - cw if side < 0 else center + corridor/2
                box = card(a, x)
                if mbox:
                    edges.append((center,bus,mid(box),bus,mid(box),box[1]))
                    ports.append((mid(box),box[1]))
            if mbox:
                junctions.append((center,bus)); last_bus = bus
            y += ch + px(10)
            row_count += 1
        y += px(5)
    if mbox and last_bus is not None:
        edges.insert(0,(center,mbox[3],center,last_bus))
        ports.append((center,mbox[3]))

    # A second executive is not automatically linked to every employee.
    spares = groups['Prompt Architect'][1:] + groups['Manager'][1:]
    if spares:
        heading('EK YÖNETİM · ATANMAMIŞ')
        for a in spares: centered(a)
    if groups['Observer']:
        heading('BAĞIMSIZ · DANIŞMAN')
        for a in groups['Observer']: centered(a)
    return Layout(w, max(int(height), y + pad), cards, headings, edges, junctions, ports, primary['id'] if primary else None)
