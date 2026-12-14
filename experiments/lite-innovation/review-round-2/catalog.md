# 第二轮分类目录｜90 笔

[回到审稿索引](README.md) · [按提交顺序核验](snapshot.json)

每行对应一个发布目录，链接指向该目录的复核说明。最右列是不可变的单笔提交。目录名按上下游分组，不按分数高低排列。

类别说明：**对照**检验算法，**接力**复用同一上游的产物，**诊断**检验机会或反例，**复核**重算或去重，**核算**统计答复或查阅成本，**反馈**用标签模拟人答，**异预算 / 异指标**另计资源或任务。分类不是验收结果。

同一字母跨目录不一定是同一问题。例如卡片 N 统计输入、准入 N 检验栈帧。一次提交也可能包含多个方案，如 U1–U3；多笔提交可能只追查同一个观察，如 AC → AD → T22b、W21 → W22 → W23、I1/I2 → AE 与 T25。后续诊断不重复计为独立创新。

普通目录中的 194 指历史函数库版本，终选列里 194/276 则是命中数。各自采用的分母和停止条件以链接内协议为准。

## 文件检索与宽池入口（22 笔）

|公开入口|类别|要核对的内容|提交|
|---|---|---|---|
|[M1-inheritance](../retrieval/M1-inheritance/README.md)|对照|沿继承关系找方法实现，235 低于去约束的 236。|[11543d68](https://github.com/YuanCXC/issue-evident/commit/11543d685b8df1a49f4a3bae31ae81074d9666e6)|
|[M2-uncovered](../retrieval/M2-uncovered/README.md)|对照|用前十遗漏词找局部片段；各臂文件命中均 234。|[3e010990](https://github.com/YuanCXC/issue-evident/commit/3e010990804bbd9b4732b1b1eb01a4ec311baea3)|
|[M3-plan](../retrieval/M3-plan/README.md)|对照|把未兑现的计划查项变成新文件查询，未超过共词。|[ac3f1ccc](https://github.com/YuanCXC/issue-evident/commit/ac3f1ccc912362768543683bcff926a3243c9126)|
|[M4-protocol](../retrieval/M4-protocol/README.md)|诊断|示例运算反查隐式协议，窗口外无可辨触发。|[2c5dc3c4](https://github.com/YuanCXC/issue-evident/commit/2c5dc3c4e4b5c7e05936ad0b1145ed2b697b77b5)|
|[M1-M4-frontier](../retrieval/M1-M4-frontier/README.md)|诊断|合并 M1–M4 的备选，核对能触及的漏项；不是实跑联合方案。|[440c69d3](https://github.com/YuanCXC/issue-evident/commit/440c69d3a7b7fb076366868151c201eea6ab5bb4)|
|[R1-binding](../retrieval/R1-binding/README.md)|复核|唯一导入绑定由另一实现重建，233 低于同额词面 236。|[ee64fb5f](https://github.com/YuanCXC/issue-evident/commit/ee64fb5f9daf47b9ac84b30564c1d02213f936aa)|
|[M5-prefix](../retrieval/M5-prefix/README.md)|对照|多榜最差前缀优先得 235，直接 237，普通计票 239。|[4be14cfb](https://github.com/YuanCXC/issue-evident/commit/4be14cfb992d2d42158ffc57d9d07e036a939d23)|
|[M6-template](../retrieval/M6-template/README.md)|对照|可变槽位文字还原；相对直接多 1，仅在开发且朴素对照也能中。|[7fcbb2e6](https://github.com/YuanCXC/issue-evident/commit/7fcbb2e6f8a1f6ea3fa006100c7c3a104b5aedbb)|
|[M7-caller](../retrieval/M7-caller/README.md)|诊断|反向调用追关键词，仅两题与直接消融分叉。|[a395f30f](https://github.com/YuanCXC/issue-evident/commit/a395f30f59c5b53b21c54ec8fd9cf93ce3d9917d)|
|[M8-landmarks](../retrieval/M8-landmarks/README.md)|对照|函数榜作为文件顺序锚点，原表与直接消融均追平。|[2685401b](https://github.com/YuanCXC/issue-evident/commit/2685401b351e8ca6da8a18c8e52eb5aa8c391ed9)|
|[M9-trace](../retrieval/M9-trace/README.md)|诊断|栈帧配合同版相邻调用，直接消融仅一题选择不同。|[1efc48cd](https://github.com/YuanCXC/issue-evident/commit/1efc48cdcc2bf65e1076080b929d93e010dec81f)|
|[M1-M9-review](../retrieval/M1-M9-review/README.md)|复核|九路逐题核对换位和胜负，区分找到新文件与机制独有收益。|[8dd4b7f4](https://github.com/YuanCXC/issue-evident/commit/8dd4b7f4661bc52b543367d9d79bfec67013772b)|
|[H1-excess](../retrieval/H1-excess/README.md)|对照|只沿基线祖先，用变更标题的词义超额提名。|[a81e9edf](https://github.com/YuanCXC/issue-evident/commit/a81e9edf437f92dab5c793e2a23ffa208c0823da)|
|[H2-cochange](../retrieval/H2-cochange/README.md)|对照|题意过滤共同演化，与 H1 共用历史输入及实现。|[61790130](https://github.com/YuanCXC/issue-evident/commit/617901304cc467dc6add41510cc753c4f178b5e2)|
|[H3-integration](../retrieval/H3-integration/README.md)|对照|分支文件是否按原对象进入主线，未超过直接消融。|[f1740af2](https://github.com/YuanCXC/issue-evident/commit/f1740af235e075274d5716a713c57f1dcc0f515a)|
|[H4-survival](../retrieval/H4-survival/README.md)|对照|合并后的对象是否原样存活到基线；沿用 H3 提取器。|[b6281f36](https://github.com/YuanCXC/issue-evident/commit/b6281f36e216ed0b844c70b435b575e0da3d1db3)|
|[H5-bridge](../retrieval/H5-bridge/README.md)|对照|历史标题桥接词衔接调用，去调用后打平。|[935ad8ee](https://github.com/YuanCXC/issue-evident/commit/935ad8eea93533c89262f14aff6f4de727907a1a)|
|[H6-diversity](../retrieval/H6-diversity/README.md)|诊断|历史调用来源的多样性，直接消融不改变决定。|[e4a4ac3a](https://github.com/YuanCXC/issue-evident/commit/e4a4ac3a269c9738612049e0982b6cd3e686d974)|
|[H7-filter](../retrieval/H7-filter/README.md)|诊断|修正迁移目录误排，四题重新可搜索，实际未救回。|[1e906295](https://github.com/YuanCXC/issue-evident/commit/1e906295777ae09d3aac4ce8b5205771a441dbd0)|
|[Linkage-112-214](../retrieval/Linkage-112-214/README.md)|复核|逐个函数核对 112、194、214-D 的阶段联系。|[c3f8ce5f](https://github.com/YuanCXC/issue-evident/commit/c3f8ce5f24d1f71ab83c7303c1a8b0ad08cef827)|
|[I1-bind](../retrieval/I1-bind/README.md)|接力|按示例实参可绑定性提名原 194 池外函数，55 题换入。|[a84101db](https://github.com/YuanCXC/issue-evident/commit/a84101db1ad38ec0a2a2688faa621a695dd65934)|
|[I2-window](../retrieval/I2-window/README.md)|接力|从进窗后缺失的全局键回填，42 次换入；与直接同选。|[d43d174a](https://github.com/YuanCXC/issue-evident/commit/d43d174a3b2ec980998049d18e1953bacf17fc67)|

## 函数表准入（17 笔）

|公开入口|类别|要核对的内容|提交|
|---|---|---|---|
|[N-traceback](../admission/N-traceback/README.md)|对照|定位栈帧所指文件和预修复行，候选覆盖未胜最近位置。|[b1d873b2](https://github.com/YuanCXC/issue-evident/commit/b1d873b2d33711f2da7f499dd767636ff040cdda)|
|[O-coverage](../admission/O-coverage/README.md)|对照|要求新席承接原问题词；额外启动 49 题，未救回、丢 1。|[6718a839](https://github.com/YuanCXC/issue-evident/commit/6718a83995a2d4964ea822ffe64ec98fd521d83f)|
|[P-prior](../admission/P-prior/README.md)|对照|给文件榜靠前但原表缺席的文件一席，198 低于 199。|[ce9322b5](https://github.com/YuanCXC/issue-evident/commit/ce9322b5f7ff1ba5017b09efbda739943c5ac1f3)|
|[Q-two-seats](../admission/Q-two-seats/README.md)|对照|两席混合达到 200；去角色或去漏文件限制也能达到。|[39cc8807](https://github.com/YuanCXC/issue-evident/commit/39cc8807d161052574cfaaf1243a8f2db3f55689)|
|[R2-single-query](../admission/R2-single-query/README.md)|对照|按身份对齐单查询与多查询提名，以 R2 取代作废的 R。|[606e3ad7](https://github.com/YuanCXC/issue-evident/commit/606e3ad78a97475436dcb6655662d2da8ee1865e)|
|[T-plan-centering](../admission/T-plan-centering/README.md)|对照|用计划成对变化扣除偶然共现，未超过未校正版。|[3e76f4c4](https://github.com/YuanCXC/issue-evident/commit/3e76f4c44bb4bba1fc3abecb160685ed63f61840)|
|[U-signature](../admission/U-signature/README.md)|对照|具名实参与函数签名匹配，含位置专用参数边界核对。|[f408e244](https://github.com/YuanCXC/issue-evident/commit/f408e244c0c18b4fe0aaf2171bb8216fa05df631)|
|[V-emitter](../admission/V-emitter/README.md)|对照|沿异常类型和文本追直接调用者，未触及新目标。|[82584df5](https://github.com/YuanCXC/issue-evident/commit/82584df5db71bf35fac9b58efd6c0907b8c1b680)|
|[W-two-seat-bound](../admission/W-two-seat-bound/README.md)|诊断|五组双席决定在旧内检最多 62；改在证据池先知挑选至多 65。|[fce11b8a](https://github.com/YuanCXC/issue-evident/commit/fce11b8adc612ac0d5c826200ce255c3c46962fb)|
|[X-joint](../admission/X-joint/README.md)|对照|扣除多源交集偶然重合，199 低于简化后的 200。|[a82395ea](https://github.com/YuanCXC/issue-evident/commit/a82395ea84354a21e0efe1af627a65291fdf89d5)|
|[Y-assertion](../admission/Y-assertion/README.md)|对照|用修复前测试断言提名，合格提名无额外目标。|[26baeaa2](https://github.com/YuanCXC/issue-evident/commit/26baeaa2c97349976ae8d934d14689039ae7553e)|
|[Z-docgap](../admission/Z-docgap/README.md)|对照|文档与实现的差异词未胜只看实现。|[a8ad53b3](https://github.com/YuanCXC/issue-evident/commit/a8ad53b3be9b2eb38f2a2332eeec43e7f3bf6f43)|
|[AA-opportunity](../admission/AA-opportunity/README.md)|对照|用其他开发仓自然漏例校准；旧内检 64，整体与只计正证据同为 200。|[b4882316](https://github.com/YuanCXC/issue-evident/commit/b4882316c4046ccf42bc4cf381afb52aea22cd4b)|
|[AB-stability](../admission/AB-stability/README.md)|对照|删训练仓仍稳定且唯一才接管；9 题接管未胜默认规则。|[a79a9c2b](https://github.com/YuanCXC/issue-evident/commit/a79a9c2b1673df129f33cffdb43a145befaff22e)|
|[AC-assignment](../admission/AC-assignment/README.md)|对照|主臂 200，替代对照 202；同触发整表切换复现相同命中。|[8e353532](https://github.com/YuanCXC/issue-evident/commit/8e35353269ec2cbf5b54dc4a6843fcd1e4b0982a)|
|[AD-switch](../admission/AD-switch/README.md)|诊断|36 组分歧路由考察同额与同分排序，仍是 AC 的四个可变样例。|[e34993d5](https://github.com/YuanCXC/issue-evident/commit/e34993d5329a5f710c70f4a66c633c63a4bf1ad3)|
|[AE-relay](../admission/AE-relay/README.md)|接力|将 I1/I2 放到 214-D 单席，区分宽池、实际入表和仍缺的终判。|[7980fccf](https://github.com/YuanCXC/issue-evident/commit/7980fccf6b18724c011229c7a69984f43cdacf72)|

## 固定十席、后处理与不同预算（16 笔）

|公开入口|类别|要核对的内容|提交|
|---|---|---|---|
|[T11-outsider](../terminal/T11-outsider/README.md)|对照|用已选与未选邻居补一席，扣未选邻居无额外命中。|[fceeadbf](https://github.com/YuanCXC/issue-evident/commit/fceeadbf343d453256cfe8b0422b7880088f4803)|
|[T12-rare](../terminal/T12-rare/README.md)|对照|稀有证据得 188，直接 186，但位置对照与 T7 也有 188。|[a3333348](https://github.com/YuanCXC/issue-evident/commit/a33333482407858ab8525c7971842263bd2b95bf)|
|[T13-agreement](../terminal/T13-agreement/README.md)|对照|宽池和静态近邻一致才换；190 仍被简化规则追平。|[5406cae6](https://github.com/YuanCXC/issue-evident/commit/5406cae67aaec4ed3d498fc46d51b876ceaef298)|
|[T14-cross](../terminal/T14-cross/README.md)|对照|交叉核准 26 次得 193；等动作和自然触发对照分开报告。|[4bb5bc89](https://github.com/YuanCXC/issue-evident/commit/4bb5bc89b1cc92f79e0039f95045f82fba43830d)|
|[T15-order](../terminal/T15-order/README.md)|异指标|仅调 T14 阅读顺序，倒数排名未胜简单顺序。|[bc55e39b](https://github.com/YuanCXC/issue-evident/commit/bc55e39b0ddd5f462d172d05febb95336ed7c59a)|
|[T16-binding](../terminal/T16-binding/README.md)|异指标|分支和结果绑定；下一条结果语句的对照更高。|[c057f184](https://github.com/YuanCXC/issue-evident/commit/c057f1842e4518e5f2747ba3468c46e0aff9b3fc)|
|[T17-inheritance](../terminal/T17-inheritance/README.md)|诊断|继承同名提名中没有遗漏目标。|[3a49c7ef](https://github.com/YuanCXC/issue-evident/commit/3a49c7ef82fb68b15cd88122d9fbba25e3bcfaf1)|
|[T18-prose](../terminal/T18-prose/README.md)|诊断|独有说明原句仅五题分叉，披露打乱方式偏差。|[b75146ae](https://github.com/YuanCXC/issue-evident/commit/b75146ae70f7a84eba864bbcdaef791fbafc36aa)|
|[T19-plan](../terminal/T19-plan/README.md)|对照|跨文件转移同一项条件与效果；分叉题中没有可补目标。|[1b009005](https://github.com/YuanCXC/issue-evident/commit/1b009005a0ed02df60c41569804cc69b7b004c5b)|
|[T20-alert](../terminal/T20-alert/README.md)|异指标|固定告警数预测整题漏检，双空槽未胜单空槽。|[1162d07d](https://github.com/YuanCXC/issue-evident/commit/1162d07d82c23c6b065f89a2c60b20d523786bdc)|
|[T21-compete](../terminal/T21-compete/README.md)|对照|以 T20 简版告警调动 T14 十席，194 与三个简化方案持平。|[b27e00ba](https://github.com/YuanCXC/issue-evident/commit/b27e00ba042d3fcbc8ce40453e641673c95bf098)|
|[T22-intake](../terminal/T22-intake/README.md)|核算|核对 25 路、239 臂的原提示复用；分开看 AA 与各对照。|[9a3d8d82](https://github.com/YuanCXC/issue-evident/commit/9a3d8d82a7be3e0614b13e4fa9cc93114bd41704)|
|[T22b-intake](../terminal/T22b-intake/README.md)|核算|增补 AB、AC，并附同触发的整表切换反证。|[755089fa](https://github.com/YuanCXC/issue-evident/commit/755089fa22f48533948d20da52db6bae5f04af61)|
|[T23-allocation](../terminal/T23-allocation/README.md)|异预算|每题 8–14 席、同仓平均十席；195 不可称为固定十席提升。|[d15b99a6](https://github.com/YuanCXC/issue-evident/commit/d15b99a669bcf1adce32c4851be40e59567bf572)|
|[T24-consensus](../terminal/T24-consensus/README.md)|对照|扣除重复提名后 145 次换人丢 4；附 T21 和 AC 身份去重。|[71586270](https://github.com/YuanCXC/issue-evident/commit/715862707cf54dd5a40bd531892f2dc6bcb6431e)|
|[T25-relay](../terminal/T25-relay/README.md)|接力|对 I1/I2 的池外提案做程序后处理，两路均为 194；保留首版断言勘误。|[d490e9a2](https://github.com/YuanCXC/issue-evident/commit/d490e9a25210fd47b61008d6770dc3bad9b64282)|

## 查看顺序、反馈模拟与判定成本（20 笔）

|公开入口|类别|要核对的内容|提交|
|---|---|---|---|
|[W12-feedback](../workflow/W12-feedback/README.md)|反馈|确认第一项后按文件与同名分配，累计找全分低于去同名。|[5658b162](https://github.com/YuanCXC/issue-evident/commit/5658b162f01199506cb6dcad7e838d8ffd18d894)|
|[W13-neighborhood](../workflow/W13-neighborhood/README.md)|反馈|按源码距离与排除间隔复查，未胜去距离和去同父级。|[bd5f6140](https://github.com/YuanCXC/issue-evident/commit/bd5f61403a22efa132eb43d664703ac62490cedf)|
|[W14-contrast](../workflow/W14-contrast/README.md)|反馈|删去共享标识符反不如保留。|[4a197ada](https://github.com/YuanCXC/issue-evident/commit/4a197adad9a984c2a63df7b46e56de303f242e55)|
|[W15-pooled](../workflow/W15-pooled/README.md)|反馈|跨题分配查看额度，连续落空后指数退避未胜线性及固定留位。|[e08a29c0](https://github.com/YuanCXC/issue-evident/commit/e08a29c0ae604648d21bd8128925e8698a7c99ad)|
|[W16-residual](../workflow/W16-residual/README.md)|反馈|先保留文件内机会，再向未命中题转移；简化版达表内上限。|[901349fb](https://github.com/YuanCXC/issue-evident/commit/901349fb87657e494d8ade0c8c0b533479299275)|
|[W17-reservation](../workflow/W17-reservation/README.md)|反馈|等额转移验证文件优先保留，局部有增益但内检与简单方案同为 60。|[aa170219](https://github.com/YuanCXC/issue-evident/commit/aa17021918f1b48e5711dbc193d58e0798ec958d)|
|[W18-switch](../workflow/W18-switch/README.md)|反馈|线索覆盖完即切换到表外，不如额外查三项的固定策略。|[41f5274d](https://github.com/YuanCXC/issue-evident/commit/41f5274dc930f20dc2b43f284a3125f3c8a600cd)|
|[W19-next-call](../workflow/W19-next-call/README.md)|反馈|从被排除项的调用样式找下一个；101 次表外查看未补回。|[3ca1e7be](https://github.com/YuanCXC/issue-evident/commit/3ca1e7be3486462653bd642dbb75dba3d66bca4e)|
|[W20-proposals](../workflow/W20-proposals/README.md)|反馈|表外多源提名有用，落空后降权与去降权同为 139。|[b504a0b1](https://github.com/YuanCXC/issue-evident/commit/b504a0b18a51082995e26a8218ee9add098a3a62)|
|[W21-null](../workflow/W21-null/README.md)|反馈|二次提名引入空项和特征差，开发多 1；见 W22、W23。|[1f22aae7](https://github.com/YuanCXC/issue-evident/commit/1f22aae778fcb699781361fb0079acf764cbdf28)|
|[W22-anchor](../workflow/W22-anchor/README.md)|反馈|对同一目标做双因素分解，去空项不降。|[0f121cdb](https://github.com/YuanCXC/issue-evident/commit/0f121cdbd53e626e412a75e72439f1dfdfcc7b17)|
|[W23-placebo](../workflow/W23-placebo/README.md)|诊断|用接近排名者替换首提名，32 种中有 13 种追平。|[fea223e6](https://github.com/YuanCXC/issue-evident/commit/fea223e61b27e8afee25a3f3c9cdf9d6681ef658)|
|[W24-placement](../workflow/W24-placement/README.md)|反馈|十次或十三次反馈后分配表外名额，均为 139 / 62。|[e43a3803](https://github.com/YuanCXC/issue-evident/commit/e43a3803f2aa8d38d2a8034c1ce08c50d955449c)|
|[W25-ordinal](../workflow/W25-ordinal/README.md)|反馈|把反馈合为首个正确位置，不能把查看次数也算成一次。|[7f45d434](https://github.com/YuanCXC/issue-evident/commit/7f45d434cfb6ce6195aaa1088b37c0551b45baa7)|
|[W26-boolean](../workflow/W26-boolean/README.md)|反馈|只问一次是非，按潜在空位选文件未胜直接问首文件。|[e78bfe2d](https://github.com/YuanCXC/issue-evident/commit/e78bfe2dc83c08226b2cfc5ca25e29465669885c)|
|[W27-local](../workflow/W27-local/README.md)|反馈|固定十项、首文件展开，开发多目标找全与只问第一项同为 14。|[05f33451](https://github.com/YuanCXC/issue-evident/commit/05f33451f2b1f902a53e5a879c3a5461f3c5deba)|
|[W28-overlap](../workflow/W28-overlap/README.md)|反馈|问两张表的交集，保住单目标仍可能伤害多目标。|[b2195373](https://github.com/YuanCXC/issue-evident/commit/b2195373233d15b03730b21b409d7327a52c0346)|
|[W29-preserve](../workflow/W29-preserve/README.md)|反馈|整文件保留与简单邻近打平，另附跨文件假设压力测试。|[6125e478](https://github.com/YuanCXC/issue-evident/commit/6125e4788fe6220a4e2e197c6ae89fd14d45729a)|
|[W30-pairs](../workflow/W30-pairs/README.md)|反馈|同询问和替换配额；双目标机会与风险数相同，去排名仍追平。|[3a4881db](https://github.com/YuanCXC/issue-evident/commit/3a4881dbd2f2e55cdd8f19c0b91b3d685fa596cb)|
|[V1-certificates](../workflow/V1-certificates/README.md)|核算|判定历史版本是否胜出的核验成本；独立复核调度与下界，不是新推理。|[65d7af77](https://github.com/YuanCXC/issue-evident/commit/65d7af779a0761b7a438db778e433256db295a24)|

## 卡片信息与新增输入（5 笔）

|公开入口|类别|要核对的内容|提交|
|---|---|---|---|
|[J-budget](../cards/J-budget/README.md)|异指标|跨卡补足尚未展示的词项，可见 120，低于直接 122。|[3140eaca](https://github.com/YuanCXC/issue-evident/commit/3140eacae12163370629e685931d2b86880006ae)|
|[K-binding](../cards/K-binding/README.md)|异指标|按参数用途调剂卡片，可见 121，低于去绑定 122。|[2f11201e](https://github.com/YuanCXC/issue-evident/commit/2f11201ebfff2018f5f0112db1eff2e82234e8dd)|
|[L-transfer](../cards/L-transfer/README.md)|异指标|共享额度多展示 3 个目标，增加都在开发，内检同为 36。|[35e18a14](https://github.com/YuanCXC/issue-evident/commit/35e18a14092d2d7fafe4ff821a238ed3cad54cfc)|
|[M-matching](../cards/M-matching/README.md)|异指标|每笔转移均不多用实际额度，112 被朴素规则追平。|[8152afa2](https://github.com/YuanCXC/issue-evident/commit/8152afa2503cfa12bed215b6507d27459f4f078b)|
|[N-ledger](../cards/N-ledger/README.md)|核算|合并 J–M 同协议差异输入，不是四项新终判结果。|[dfefd893](https://github.com/YuanCXC/issue-evident/commit/dfefd893abe20f386040143d9edf06ca7e5a171d)|

## 配置、契约与测试材料（6 笔）

|公开入口|类别|要核对的内容|提交|
|---|---|---|---|
|[CFG-A-declaration](../config/CFG-A-declaration/README.md)|对照|配置声明对直接读取，开发排名未过。|[6f432a6d](https://github.com/YuanCXC/issue-evident/commit/6f432a6d6ed635f68eec3da2242badf962d08674)|
|[CFG-B-receiver](../config/CFG-B-receiver/README.md)|对照|共同接收者约束；前十多 1，首位丢 1，倒数排名未过。|[9dff8439](https://github.com/YuanCXC/issue-evident/commit/9dff8439b7d61d7d1f4261234e5744018d3df4fe)|
|[CFG-C-fixture](../config/CFG-C-fixture/README.md)|对照|测试初始化的依赖线索；倒数排名提升，前十少 1。|[d3939d6e](https://github.com/YuanCXC/issue-evident/commit/d3939d6e2151e9baceea129bb8165277c0e5e89d)|
|[CFG-C2-order](../config/CFG-C2-order/README.md)|异指标|复用 C，锁定十席只重排，内检未胜直接消融。|[1d2ec7e2](https://github.com/YuanCXC/issue-evident/commit/1d2ec7e2730bd7315369e7be0741e234a46ba8a2)|
|[CFG-D-headings](../config/CFG-D-headings/README.md)|对照|测试组织标题区分组件和行为；开发未过。|[3a7679f9](https://github.com/YuanCXC/issue-evident/commit/3a7679f911f740bb8b305cb74094472690cc5356)|
|[CFG-overlap](../config/CFG-overlap/README.md)|复核|B、C 补回的是同题同文件，直接对照也能找到。|[a3c8d0b9](https://github.com/YuanCXC/issue-evident/commit/a3c8d0b98aa01c511ceab1093a01736cde620833)|

## 文件排序稳健性（3 笔）

|公开入口|类别|要核对的内容|提交|
|---|---|---|---|
|[U1-U3-text](../robustness/U1-U3-text/README.md)|对照|同一包包含去重复、保方向、组合排他三组检验，均未过。|[0e878133](https://github.com/YuanCXC/issue-evident/commit/0e8781336bb1d55e19dd6e1697cea5629ecbd77f)|
|[U4-ablation](../robustness/U4-ablation/README.md)|对照|在旧 044 检索分支缺失下做压力测试，不是重跑整个索引。|[968e7471](https://github.com/YuanCXC/issue-evident/commit/968e7471f5195e7d46035f861fef658e8919820c)|
|[U5-posterior](../robustness/U5-posterior/README.md)|异指标|U5 与 U5-B 在终判后回看文件；复杂校正未超过普通票数与顺位。|[4b8b5f5e](https://github.com/YuanCXC/issue-evident/commit/4b8b5f5e73019aabb55d05a31dff41a81d7d1a62)|

## 证据核验成本（1 笔）

|公开入口|类别|要核对的内容|提交|
|---|---|---|---|
|[L1-certificate](../verification/L1-certificate/README.md)|异指标|精确复核新增事实与候选顺序；冷读取字节未胜去联合证书与候选优先。|[fd1ae47b](https://github.com/YuanCXC/issue-evident/commit/fd1ae47b8f9f7ffaa6b7c0440b41e264b0b763dc)|
