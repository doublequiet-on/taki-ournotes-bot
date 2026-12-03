import json
import re
import sys
from pathlib import Path

def reading(text):
    for pattern, template in [
        (r"延长(\d+(?:\.\d+)?)秒", "+{}秒"),
        (r"LIFE回复(\d+)", "+{} LIFE"),
        (r"有(\d+)%的概率", "{}%"),
        (r"抽选条累积(\d+(?:\.\d+)?)%", "+{}%"),
        (r"最多(?:可触发)?(\d+)次", "最多{}次"),
        (r"判定范围扩大(\d+)%", "+{}%"),
        (r"最高(\d+(?:\.\d+)?)%", "上限{}%"),
        (r"得分提升(\d+(?:\.\d+)?)%", "+{}%"),
    ]:
        values = re.findall(pattern,text)
        if values:
            return template.format(format(max(map(float,values)),"g"))
    raise ValueError(text)

if __name__ == "__main__":
    cards = json.loads(Path(sys.argv[1]).read_bytes())
    for card in cards:
        for skill in card["display"]["skills"]:
            skill["reading"] = reading(skill["description"])
    print(json.dumps(cards,ensure_ascii=True))
