# GCE 最新论文库 · Latest GCE Papers

遗传密码子拓展、蛋白质定向进化、酶工程与超声前药四个主题的最新论文库，按主题检索收录，带出版社图形摘要。点击主题即可浏览配图、摘要和原文。

改编自 [GCE-scholar](https://github.com/methanosarcina/GCE-scholar)（ORCID 学者画廊）。改动只在一处：收录按主题词，不按固定作者 ORCID。

## 启动

浏览本地快照需要 Python 3.10+；补充配图数据需要安装 requirements.txt 中的依赖：

```sh
python server.py
```

打开 http://127.0.0.1:8765 。本地版和 GitHub Pages 均展示已同步的数据快照。

## 主题与匹配规则

- 四个主题固定在 topics.json：遗传密码子拓展、蛋白质定向进化、酶工程、超声前药。每主题一条 Europe PMC 查询（TITLE_ABS 字段检索）加 Crossref 补查用的词表。
- 论文须在标题或摘要中出现主题词才收录；作者姓名或机构不能授予准入资格。
- 定向进化限定在蛋白或酶；酶工程要求同时出现 amino acid 或 protein；超声前药不含裸词 sonodynamic（其文献多为声动力癌症治疗，与前药不是同一主题）。
- 搜索框仅筛选已收录的论文标题、摘要、期刊，不改变主题或查询数据源。
- 一篇论文可属于多个主题；“全部主题”视图按 DOI 去重。

## 论文分类（各主题自有维度）

- 四个主题各有一套分类维度，规则在 categories.json，分类逻辑在 classify.py。共享维度：文献类型、研究性质、应用方向；gce-core 另有宿主、合成酶体系、创新点；定向进化另有宿主、进化方式、创新点；酶工程另有宿主、工程策略、创新点；超声前药另有负载类型、机制/递送。
- 文献类型优先用 Europe PMC 的 pubType 映射（综述/研究论文/方法/观点·评论）；Crossref 来源的论文无 pubType，用标题关键词回退。其他维度按标题与摘要的关键词匹配，同一维度可多选；无匹配时记为“未明确”（研究性质、创新点、应用方向及各主题专属维度可为空）。
- 宿主与合成酶体系在标题或摘要中很少出现，因此“未明确”占比高；研究性质、创新点、应用方向及各主题专属维度是启发式规则，分类结果仅供筛选参考。
- 新收录的论文在 collect.py / crossref.py 的规范化环节按所属主题自动分类；回填时 merge_chunk.py 会保留已打好的分类。给已收录论文补分类用 `python classify_catalog.py`。
- 页面上的分类筛选框按当前主题显示其维度；“全部主题”视图不显示筛选框。

## 更新数据

```sh
python -m pip install -r requirements.txt
python collect.py --days 365 --figures 4
python crossref.py
python enrich.py --all-oa
python publisher.py
python graphics.py --repository-limit 150 --max-seconds 600
python -m unittest discover -s tests
```

更新默认遍历全部主题查询的滚动 365 天窗口。保留 --days 可改窗口（例如 --days 30 只取近 30 天）。GitHub Actions 的 Refresh library 工作流每天自动运行一次，也可以在 Actions 页面手动运行；数据有变化时会提交到 main，并由 Deploy Pages 自动发布新快照。

采集失败保留原有符合主题的记录。更新会保留已核对的配图。图片及论文的许可不属于本仓库代码的 MIT 许可范围。

## 发表日期

- 卡片和论文详情显示来源实际提供的日期；“最新发表”和“最早发表”按年、月、日排序，同年论文也按日期排列。
- 优先显示 Europe PMC 的 electronicPublicationDate（在线发表）；详情同时保留期刊原始出版日期 dateOfPublication。
- 缺少具体日时显示 YYYY-MM 并注明“未提供具体日”；仅有年份时显示 YYYY 并注明“仅提供年份”。
- 不将可能补齐了月、日的 firstPublicationDate 或 printPublicationDate 当作精确日期，也不使用收录、创建或修订日期代替发表日期。排序时缺失月、日采用对应区间起点；页面仍保留真实精度。
- Refresh library 成功完成后通过 workflow_run 触发 Pages 发布，保证定时更新会出现在网站上。修改 collect.py 时先进行一次不抓取新图片的元数据刷新。

## 配图

- enrich.py 只补开放获取全文的 PMC 插图，按 PMCID 匹配图片，不能新增论文。
- 出版社 Visual / Graphical Abstract：`python publisher.py` 根据已有论文的 DOI 访问出版社公开原文，核对页面 DOI 后，仅选取明确标注为 Graphical Abstract、Visual Abstract、TOC Graphic，或位于原文摘要区的图片。普通正文第一图、社交预览图和期刊标志不视作摘要图。找到的出版社摘要图优先展示，并保留原有配图记录和来源。
- 结果保存在 data/publisher-graphics.json，覆盖情况和逐篇状态也可在网页查看。`--limit 80` 可限制本次检查数量；`--retry-network` 只重试网络或图片请求失败；`--retry` 可重查所有尚未配图的条目；`--apply-only` 只应用缓存。首次默认检查所有未尝试 DOI，后续只补充新条目。有些期刊没有摘要图；“未检测到”仅表示本次解析未找到。遇到登录、403 或验证页面不会绕过；同一站点持续拒绝访问时，剩余论文标记为暂缓，不能算作已逐篇检查。
- 对于已能在普通浏览器打开、但自动请求被 403 拒绝的公开摘要页，维护者可导出只含页面 DOI、Visual Abstract 区块的 JSON 快照（字段 `doi`、`source`、`html`），运行 `python publisher.py --page-snapshot snapshot.json`。仅接受已在主题目录中的 DOI，并重新验证图片的实际 GET 响应；不会新增论文或导入浏览器登录信息。带签名有效期的公开图片保存在 `assets/publisher/`，详情保留出版社出处；这些图片不适用代码的 MIT 许可。自动更新与 Pages 发布均会保留这些文件。

## 无需人工操作的批量配图

运行 python graphics.py 即可按目录中已确认的 DOI 批量补图，不需要浏览器、鼠标、登录状态或逐篇页面快照。

- 出版社 RSS：publisher-feeds.json 保存 ACS 官方期刊 RSS 目录，也支持为其他出版社配置期刊级 feeds 链接；不需要为每篇文章编写规则。程序读取所需期刊的 ASAP 和当前期 RSS，仅匹配已有 DOI，验证图片实际内容后缓存到本站。普通 RSS 配图标为“期刊目录图”；只有来源明确标为 Graphical/Visual Abstract 时才标为“摘要图”。
- 开放仓储：通过 NCBI 于 2026 年更新的 PMC Cloud API 发现文章版本，核对元数据和 JATS 中的 DOI；只采用明确标注为图形摘要、且官方元数据提供了媒体下载地址的图片。未提供媒体文件时不拼接或猜测地址。
- 更新与重试：data/automatic-graphics.json 缓存成功结果、各来源状态和重试时间；每轮默认检查 150 篇尚未核实的仓储记录。失败不清除已有图片；期刊目录图不会覆盖已核实的摘要图。带签名或普通图片均校验后保存为本地资产。
- GitHub 的每日 Refresh library 会运行批量配图。也可单独运行 Actions → Refresh illustrations；修改采集模块或 RSS 配置后会自动运行。刷新成功后自动发布 Pages，两个写数据的工作流会排队执行，避免提交冲突。

常用命令：

```sh
python graphics.py --rss-only
python graphics.py --repository-only --repository-limit 150
python graphics.py --retry --max-seconds 600
python graphics.py --apply-only
```

RSS 通常只含近期文章；历史论文需由开放仓储或可访问的出版社页面补充。受限页面、仓储没有发布的媒体文件、没有图形摘要的文章，无法保证全部自动取得。它们会保留真实状态，后续按重试计划继续检查，不用正文第一图假冒摘要图。

官方数据接口：[ACS RSS](https://pubs.acs.org/pages/rss)、[PMC Cloud](https://pmc.ncbi.nlm.nih.gov/articles/PMC4132287/)。之前的 page-snapshot 导入仅作为可选维护工具，自动工作流不调用它。

## GitHub Pages

将源码上传到公开仓库。在 Settings → Pages 中选择 GitHub Actions，然后运行 Deploy Pages。工作流发布网页、主题配置、论文快照和来源核对报告。

GitHub Pages 发布地址以实际部署成功为准；手机和电脑均可通过浏览器访问。

## 来源

[Europe PMC API](https://europepmc.org/RestfulWebService)；[Crossref API](https://api.crossref.org/)。Crossref 只补充标题或摘要出现主题词的近期期刊论文，Europe PMC 已有记录优先保留。

## 最新论文的补充来源

Europe PMC 尚未收录的新论文，由 `python crossref.py` 按主题词从 Crossref 的出版社登记数据补充。每天默认查询近 365 天的期刊论文；只有标题或摘要含主题词才收录，不按姓名补入。与已有目录按 DOI 去重，Europe PMC 已有记录保留原元数据。

成功记录保存到 `data/crossref.json`，查询失败时沿用此前已通过主题核对的缓存。每天先更新 Europe PMC，再补充 Crossref，最后执行配图。详情页标明元数据来源；Crossref 没有提供摘要或图片时不会编造。

## 手机访问与静态构建

本地启动 `python server.py` 会先生成 `_site/`，GitHub Pages 也使用 `python build.py --output _site` 构建。网页只读取主题名单、小索引和当前主题分包，切换主题时再加载对应文件；原始 `data/catalog.json` 仍保留供兼容使用。构建会复核每篇论文的主题标签。

页面使用系统字体，不等待外部字体服务；启动不依赖 `structuredClone`、可选链或空值合并语法。请求超时或失败会在首屏提供“重新加载”，不再一直显示“正在读取文献”。重新发布时网页资源的版本号可让手机读取修复版本。

## 交给其他 agent 维护

参见 HANDOFF.md。仓库内包含 AGENTS.md、gce-latest-maintainer Skill 和只读诊断脚本；支持项目级 Agent Skills 的工具可按自己的发现规则加载。Skill 提供维护方法，项目源码/缓存提供状态，发布时使用新工具自己的 GitHub 授权。
