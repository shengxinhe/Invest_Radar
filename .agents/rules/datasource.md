# 数据源铁律（改抓取层前必读）

来源：2026-12-13 对 17 个资讯/行情源的全量实测（`out/probe*.py`）。
违反下列任一条，接口不会报错，而是**静默返回空**——`py_compile` 和单元测试都发现不了。

## 1. 巨潮全文检索：不能传日期参数

```python
# ❌ 会返回 total=0，看起来像"没有数据"
payload = {"searchkey": "铜价", "sdate": "2025-12-13", "edate": "2026-12-13",
           "isfulltext": "true"}

# ✅ 正确：服务端不传日期，全部本地过滤
payload = {"searchkey": "铜价", "isfulltext": "true",
           "sortName": "pubdate", "sortType": "desc", "pageNum": "1", "pageSize": "90"}
```

实测对照（关键词「铜价」）：

| 参数 | total |
|---|---|
| `isfulltext=false`（只搜标题） | 0 |
| `isfulltext=true` + `sdate/edate` | 0 |
| `isfulltext=true`，不传日期 | 10460 |

`seDate="起~止"` 参数被完全忽略，不要指望它。
代码位置：`websearch._fetch_cninfo_fulltext`。

## 2. 互动易只覆盖深市

| 代码 | 类型 | 互动易 total |
|---|---|---|
| 002594 | 深主板 | 241 |
| 000001 | 深主板 | 15 |
| 600500 | 沪主板 | **0** |
| 601318 | 沪主板 | **0** |

沪市问答在上交所 e 互动（`sns.sseinfo.com`），2026-12-21 已接入：
`fetcher.get_interactive` 按市场分流（沪市 e 互动 / 深市巨潮），巨潮路径对
`6`/`9` 开头的短路**不要去掉**——否则每次同步都白跑两次 HTTP。
e 互动正确路径：POST `ajax/getCompany.do`（data=代码）拿 uid →
POST `ajax/userfeeds.do?typeCode=company&type=11&uid=` 解析问答 HTML。
`ajax/feeds.do` keyword 搜索返回 500、`allcompany.do` 按 code 查无结果，勿用。

## 3. 个股资讯的分工

- **主力**：新浪 `vip.stock.finance.sina.com.cn/corp/go.php/vCB_AllNewsStock/symbol/sh600500.phtml`
  → GBK HTML 的 `datelist` 区块，约 40 条，时间倒序。正则见 `_fetch_sina_news`。
- **补充**：东财 F10 `emweb.securities.eastmoney.com/PC_HSF10/NewsBulletin/PageAjax?code=SH600500`
  → `gszx.data.items`，**固定 10 条**，`pageSize/pageIndex/type` 参数全部无效。
  注意字段名是 `gszx`（不是 `zxxx`）。
- **必须过滤**：F10 会混入 ETF/行业噪声（宁德时代实测首条为「主动ETF总规模降至…」），
  所有 F10 条目过 `_filter_stock_news(code, name, items)`，按代码/名称/关注池 tags 匹配。

## 4. 死接口清单（不要尝试复活）

| 接口 | 症状 |
|---|---|
| 东财 `search-api-web/search/jsonp` | 结果只剩 `passportWeb`，`cmsArticleWebOld` 恒空 |
| 同花顺 `news.10jqka.com.cn/tapp/news/push/stock/` | 忽略 `code` 参数，返回全站流，20 条 0 命中 |
| 腾讯 `proxy.finance.qq.com/ifzqgtimg/appstock/news/info/search` | `type param error` / `limit param error` |
| 财联社 `cls.cn` 旧 API | 站方迁 Next.js，全部 404 |
| 华尔街见闻 `api-one.wallstcn.com` | 本机 SSL 握手失败 |
| 财联社 `nodeapi/updateTelegraphList` / `v1/roll/get_roll_list` | 2026-12-21 实测 404 / 超时；电报页 `__NEXT_DATA__` 无数据，整源跳过 |
| 雪球热帖接口（无 cookie） | 直接超时；必须先访问首页拿访客 cookie（`xq_a_token`，站方自动下发） |
| 证监会 `https://www.csrc.gov.cn` | 超时；用 `http://` 可用 |

## 5. 请求纪律

- 东财（`*.eastmoney.com`）**一律**走 `em_get()`：串行、间隔 ≥1.2s、随机抖动、复用会话。
  批量循环里逐只打东财是封 IP 的头号原因。
- 腾讯 / 新浪 / 巨潮走 `sess_get` / `sess_post`（`trust_env=False`，国内源走代理会 SSL 断连）。
- 东财 `np-listapi` 的 `column` 参数被忽略（345/347/350/353 返回同样内容），
  多栏目去重没有实际增益。
- 扩源第二批（2026-12-21 实测）：华尔街见闻用新域名
  `api-one-wscn.awtmt.com/apiv1/content/lives`；金十
  `flash-api.jin10.com/get_flash_list` 需 `x-app-id` 头且必须过滤
  `lock=true` 的 PLUS 锁定条目；东财涨停/炸板/跌停池
  `push2ex.eastmoney.com/getTopic{,Z,ZB,DT}Pool` 走 em_get，`date=`最近交易日；
  雪球热帖间隔 ≥5s 只取标题与计数；股吧解析 list 页内嵌 `article_list` JSON；
  政策源间隔 ≥5s（国务院 `ZUIXINZHENGCE.json`、证监会 http 首页 c100028、
  上交所/深交所新闻列表 HTML）。快讯跨源去重用标题指纹
  （`fetcher.title_fingerprint`），不要改回 url 作 source_id。

## 6. 自检

```powershell
# 6 个核心源连通性 + 延迟
curl http://127.0.0.1:8000/api/system/sources

# 行业词检索（应 >0 条；为 0 说明日期参数又被加回去了）
curl "http://127.0.0.1:8000/api/websearch?q=%E9%93%9C%E4%BB%B7&limit=5"

# 全量探活
python out\probe_news.py
```
