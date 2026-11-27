"""Print the first 30 lesson divs with their raw HTML to understand exact format."""
from bs4 import BeautifulSoup

with open('wat_debug.html', encoding='utf-8') as f:
    html = f.read()

soup = BeautifulSoup(html, 'html.parser')

# Block time map from rozklad_container header
# Pattern: block1=08:00-09:35, block2=09:50-11:25, ...
BLOCK_TIMES = {
    'block1': ('08:00', '09:35'),
    'block2': ('09:50', '11:25'),
    'block3': ('11:40', '13:15'),
    'block4': ('13:30', '15:05'),
    'block5': ('16:00', '17:35'),
    'block6': ('17:50', '19:25'),
    'block7': ('19:40', '21:15'),
}

lessons = soup.find_all('div', class_='lesson')
print(f'Total lesson divs: {len(lessons)}')
print()

for i, div in enumerate(lessons[:30]):
    print(f'=== Lesson {i+1} ===')
    print('RAW HTML:', div.decode_contents()[:600])
    print('TEXT:', div.get_text('|', strip=True))
    # Find child divs/spans
    for child in div.children:
        if hasattr(child, 'name') and child.name:
            print(f'  <{child.name} class="{child.get("class")}">', child.get_text(strip=True)[:100])
    print()
