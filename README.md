# 数据管道 · EBD 官方版（仅限非商用）

## 一、下载两份文件（一次性，免费）
去 <https://ebird.org/data/download>（需登录并同意条款），做一次**自定义下载**，按州筛选（如 California）：
1. **eBird Basic Dataset（观测数据）** → 得到 `ebd_US-CA_relXXXX.txt`（每行=某清单里的一种鸟）
2. **Sampling Event Data（清单数据）** → 得到 `ebd_sampling_relXXXX.txt`（每行=一次清单，算分母用）

Sifar数据请联系内部管理员获取

两个都要——分子(报告了某鸟的清单数)来自①，分母(清单总数)来自②。
文件较大，**建议先拿一个小州或先解压后截取几万行验证**，跑通再换整个加州。

## 二、运行
```bash
pip install pandas
python sifar_ebd_pipeline.py ^
    --obs ebd_US-CA_relXXXX.txt ^
    --sampling ebd_sampling_relXXXX.txt ^
    --state US-CA --out ca_rarity.csv
```
（Windows PowerShell 里续行用反引号 `` ` ``；或直接写成一行。）

输出 `ca_rarity.csv`，字段和之前的样例表一致：
`state, county_code, week(1-48), month, common_name, scientific_name, frequency, n_detections, n_checklists, rarity_tier`

## 三、频率怎么算的（与官方一致）
```
frequency(县,周,鸟) = 该县该周「报告了该鸟的 complete checklist 数」
                     ÷ 该县该周「complete checklist 总数」
```
- 只用 **complete checklist**（`ALL SPECIES REPORTED=1`，即“全都记了”），这样“没记=没看到”才成立；
- **共享清单**（同 `GROUP IDENTIFIER`）只算一次；
- 只统计能定种的（`species/issf`），过滤 `spuh`、`slash`、`hybrid`；
- 某(县,周)清单数 < 30 → 标 `low_confidence`，不硬判稀有。

## 四、小贴士
- 想更快验证：先 `head -n 200000 ebd_US-CA_...txt > small.txt` 拿小样本跑通。
- 扩展到全美：每个州各下一份 EBD，循环跑；按季度重算即可（频率是慢变量）。
- 想要“建模后的概率”而非“历史频率”：升级到 Status & Trends（R 包 `ebirdst`），见主 README 第 8 节。

数据来源：Sifar Company, eBird.org.
