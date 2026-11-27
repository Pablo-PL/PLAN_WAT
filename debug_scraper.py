import requests
from bs4 import BeautifulSoup

r = requests.get(
    'https://planzajec.wcy.wat.edu.pl/pl/rozklad?grupa_id=WCY25KX2S0',
    headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'pl-PL'},
    timeout=20,
)
html = r.text
soup = BeautifulSoup(html, 'html.parser')

# Save full HTML for inspection
with open('wat_debug.html', 'w', encoding='utf-8') as f:
    f.write(html)
print(f'Full HTML saved to wat_debug.html ({len(html)} bytes)')

# Tables
tables = soup.find_all('table')
print(f'\nTables found: {len(tables)}')
for i, t in enumerate(tables[:5]):
    rows = t.find_all('tr')
    print(f'  Table {i}: class={t.get("class")} rows={len(rows)}')
    if rows:
        print('  First row text:', rows[0].get_text(' | ', strip=True)[:200])

# Div classes
divs = soup.find_all('div', class_=True)
class_names = set()
for d in divs:
    for c in (d.get('class') or []):
        class_names.add(c)
print('\nDIV classes (sorted):', sorted(class_names)[:80])

# Any element with "rozklad" or "plan" or "zajec" in class/id
for tag in soup.find_all(True):
    cls = ' '.join(tag.get('class') or [])
    tid = tag.get('id') or ''
    if any(k in cls.lower() or k in tid.lower() for k in ['rozklad','plan','zaj','lesson','event','timetable','schedule','slot','przedm']):
        print(f'\nInteresting tag: <{tag.name} id="{tid}" class="{cls}">')
        print('  Text:', tag.get_text(' ', strip=True)[:300])
