"""Conservative local classification. Unknown observations never become actions."""
import heapq
import json


MAX_STEPS = 256
TABS = {'home', 'shop', 'account', 'profile', 'search', 'cart', 'wallet', 'library', 'favorites'}


def infer_navigation(info, size, scale, coords, source, destination):
    """Require a unique static hit plus independent native destination evidence."""
    if not info or len(coords) != 2:
        return None
    w, h = size
    px, py = coords

    def boxes(items):
        for item in items:
            x, y, width, height = [round(v*scale) for v in item['box']]
            if 0 <= x < x+width <= w and 0 <= y < y+height <= h:
                yield item['name'], [x,y,width,height], item['button'], item['selected']

    before, after = list(boxes(info['before'])), list(boxes(info['after']))
    if not before or not after:
        return None

    def header(items):
        titles = [(name, box) for name,box,button,_ in items if not button and
                  name in TABS | {'debug settings'} and box[1]+box[3] <= h*.19]
        if len(titles) == 1:
            name, box = titles[0]
            return name.replace(' ', '_'), box
        return None, None

    def tabs(items):
        return [(name,b,selected) for name,b,button,selected in items if button and
                name in TABS and b[1] > h*.8 and b[2] < w*.4 and b[3] < h*.2]

    old, new = tabs(before), tabs(after)
    hits = [name for name,(x,y,a,b),button,_ in before if button and
            x <= px < x+a and y <= py < y+b]
    # Some lists expose a static label instead of a full-width button.
    # Restrict this exception to a unique Debug row on the Account page.
    rows = [b for n,b,_,_ in before if n == 'debug' and b[1] <= py < b[1]+b[3]]
    if not hits and len(rows) == 1 and rows[0][0] <= px < w*.82:
        hits = ['debug']
    if len(hits) != 1:
        return None
    key = hits[0]
    origin, landmark = header(before)
    end, anchor = header(after)
    if key == 'debug':
        if (len(rows) != 1 or origin != 'account' or end != 'debug_settings' or
                not any(n == 'environments' for n,*_ in after)):
            return None
    elif key in ('back', 'close', 'help', 'support', 'settings', 'orders'):
        # Only toolbar buttons between independently recognized screens.
        # Never infer the destination of an unfamiliar dismiss action.
        if not source or not destination or source == destination or py > h*.19:
            return None
        matches = [b for n,b,button,_ in before if n == key and button]
        if len(matches) != 1 or matches[0][1]+matches[0][3] > h*.19:
            return None
        if key not in ('back', 'close') and destination != key:
            return None
        if any(n == key and b == matches[0] for n,b,_,_ in after):
            return None
        return key, destination, None, None, None, matches[0]
    elif key in TABS:
        names = [n for n,_,_ in old]
        if (py < h*.8 or len(names) < 2 or len(set(names)) != len(names) or
                key not in names or names != [n for n,_,_ in new]):
            return None
        previous = [n for n,_,selected in old if selected]
        selected = [n for n,_,active in new if active]
        if previous == [key] or (selected and selected != [key]):
            return None
        if source is None and origin is None and previous in (['shop'], ['home']):
            origin = previous[0]
            landmark = [w//20, h//11, w//3, h//18]
        if destination is None and end is None and key in ('shop','home') and selected == [key]:
            end, anchor = key, [w//20, h//11, w//3, h//18]
        # Restored nested tabs are different screens. Never infer them from tab state.
        if (key == 'account' and end == 'debug_settings' and selected == [key]
                and any(n == 'environments' for n,*_ in after)):
            key = 'account_restored_debug'
        elif end != key and not (destination in ('home','shop') and key in ('home','shop')
                               and selected == [key] and end is None):
            return None
    else:
        return None
    if source is None and origin is None:
        return None
    if not (destination or end) or (destination or end) == (source or origin):
        return None
    return (key, destination or end, None if destination else anchor,
            None if source else origin, None if source else landmark, rows[0] if key == 'debug' else None)


def edge_cost(key, item):
    """Prioritize verified predictable paths over conditional tab restores."""
    if item.get('status') in ('blocked', 'stale', 'retired'):
        return None
    failures = item.get('failures', 0)
    penalty = 4 * failures / (1 + failures + item.get('successes', 0))
    return round(1 + penalty + (4 if '_restored_' in key else 0), 4)


def paths(screens, start):
    """Least-cost verified paths within the action limit."""
    if start not in screens:
        return {}
    found = {}
    queue = [(0, start, [])]
    while queue:
        cost, source, route = heapq.heappop(queue)
        if source in found:
            continue
        found[source] = route
        if len(route) >= MAX_STEPS:
            continue
        for key, item in screens[source]['controls'].items():
            end = item.get('to')
            weight = edge_cost(key, item)
            if end in screens and end not in found and weight is not None:
                heapq.heappush(queue, (cost + weight, end, route + [source+'.'+key]))
    del found[start]
    return found

def saved_layouts(state, app, exclude=None):
    """Read compatible device memories without depending on generated exports."""
    for path in sorted((state/'visual').glob('*/*.json')):
        if path == exclude:
            continue
        try:
            memory = json.loads(path.read_text())
            scope = memory['scope']
            if scope['app'] == app and 'zoom' in scope:
                yield path.stem, memory
        except (OSError, ValueError, KeyError, TypeError):
            continue


def navigation_hints(state, app, path, screens, source=None):
    """Return names only. Bindings and authorization stay device-local."""
    hints = set()
    for _, memory in saved_layouts(state, app, path):
        try:
            other = memory['screens']
            for name, screen in other.items():
                if source and source != name:
                    continue
                local = screens.get(name, {}).get('controls', {})
                for key, item in screen['controls'].items():
                    dest = item.get('to')
                    if (dest in other and item.get('status', 'verified') == 'verified'
                            and local.get(key, {}).get('to') != dest):
                        hints.add((name, key, dest))
        except (KeyError, TypeError, AttributeError):
            continue
    return sorted(hints)
