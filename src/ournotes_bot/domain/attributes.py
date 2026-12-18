# L3
# Input: 玩家输入的颜色名称。
# Output: 游戏属性编号及官方简中名称。
# Pos: Domain / 歌曲、卡牌及活动共用的属性词表。
# Effects: None.

ATTRIBUTE_NAMES = {1: "绯红", 2: "绀碧", 3: "翡翠", 4: "琉金", 5: "紫苑"}
ATTRIBUTE_ALIASES = {
    word: key
    for key, words in (
        (1, "红 紅 红赤 紅赤 绯红 緋紅 red ruby"),
        (2, "蓝 藍 绀碧 紺碧 blue azure"),
        (3, "绿 綠 翡翠 green jade"),
        (4, "黄 黃 山吹 琉金 yellow amber"),
        (5, "紫 紫苑 purple violet"),
    )
    for word in words.split()
}


def attribute_id(text: str) -> int | None:
    return ATTRIBUTE_ALIASES.get(text.casefold().removesuffix("属性").removesuffix("色"))
