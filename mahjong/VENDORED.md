# vendored: mahjong (日麻规则库)

- 来源：https://github.com/MahjongRepository/mahjong
- 版本：2.1.0，commit 208097ae31db4dca99641fc77be7829b2a9c47f3（2026-11-05 vendor）
- 许可：MIT（见同目录 LICENSE.txt）
- 用途：和了判定（agari）/ 役种与点数（hand_calculating）/ 向听数（shanten）。
  斗地主/麻将批「明确不做」唯一破例，源码方式进库：不 pip、部署不变。
- 内部全用绝对 import（`from mahjong.xxx`），所以必须放在**项目根级** `mahjong/`
  才能零改动 import；升库时整目录替换即可。
- 防伪不受影响：本库只是判定函数，牌山/手牌/出牌权威全在本站服务端。
