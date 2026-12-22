DIRS = [
 [
  {
   "hyp": "现有 9,600 张训练样本全部来自固定几何渲染器，模型对旋转与尺度变化较敏感。协调者判断数据多样性不足是验证集错例的主要来源，计划在不改变模型结构和推理耗时的前提下增强几何变换，并小比例启用 Mixup。",
   "changes": [
    "transforms.py：随机旋转 ±15° → ±25°，新增 0.90–1.10 随机缩放",
    "对 50% 的批次启用 Mixup（α=0.2），其余批次保持原样",
    "训练轮数由 20 增至 24，以匹配更复杂的增强分布"
   ],
   "diff": [
    "# data/transforms.py",
    "- rotate_deg = 15",
    "+ rotate_deg = 25",
    "+ scale_range = (0.90, 1.10)",
    "# data/loader.py",
    "+ mixup_alpha = 0.2   # p=0.5 batch",
    "- epochs = 20",
    "+ epochs = 24"
   ],
   "recipe": "增强配方：随机旋转 ±25°、缩放 0.90–1.10、Mixup α=0.2（仅 50% 批次）；其余几何增强沿用基线。",
   "risk": "增强过强可能导致欠拟合，验证集前 5 个 epoch 可能低于基线。",
   "lesson": {
    "win": "在当前数据规模下，更强几何增强与 Mixup 组合能带来稳定提升，可作为后续组合优化的候选组件。",
    "lose": "单独加强几何增强未能超过当前最佳，可能存在增强过强或与现有正则叠加的问题，后续需降低强度再试。",
    "fail": "增强配置未引发执行失败；若失败应优先检查数据变换与批处理维度。"
   }
  },
  {
   "hyp": "当前卷积网络模型 8.6 MB、推理延迟仍有压缩空间。前期实验提示部分通道存在冗余，计划裁剪第一、二段卷积通道并做短时 BN 校准，目标是在准确率损失可控的前提下降低延迟与模型体积。",
   "changes": [
    "models/cnn.py：第一段卷积 32→24 通道，第二段 64→48 通道",
    "剪枝后执行 2 个 epoch 的 BN 校准（冻结其余参数）",
    "批大小 64→48，保持学习率与优化器不变"
   ],
   "diff": [
    "# models/cnn.py",
    "- Conv2d(3, 32, 3, padding=1)",
    "+ Conv2d(3, 24, 3, padding=1)",
    "- Conv2d(32, 64, 3, padding=1)",
    "+ Conv2d(24, 48, 3, padding=1)",
    "# train.py",
    "+ calibrate_bn(epochs=2)",
    "- batch_size = 64",
    "+ batch_size = 48"
   ],
   "recipe": "训练数据划分不变；剪枝后使用原训练集的 20% 做 BN 统计量校准，不使用验证集参与反传。",
   "risk": "剪枝幅度偏大可能带来准确率下降；BN 校准若不足会放大分布偏移。",
   "lesson": {
    "win": "通道剪枝配合 BN 校准可以在准确率基本持平的情况下降低延迟和体积，值得作为压缩方向的基线策略。",
    "lose": "当前剪枝比例下准确率未超过最佳，说明通道冗余可能集中在未裁剪的层，或校准轮数不足。",
    "fail": "剪枝后可能出现形状不匹配或内存异常，应回退到上一个可用结构并缩小裁剪比例。"
   }
  },
  {
   "hyp": "最近多次实验的验证 loss 在后期出现震荡，协调者怀疑余弦退火末期学习率安排不合理。改为 2 个 epoch 线性 warmup 加余弦退火至 1e-5，并提高权重衰减，观察训练稳定性是否改善。",
   "changes": [
    "新增 warmup 2 个 epoch，峰值学习率保持 1e-3",
    "scheduler：StepLR → CosineAnnealingLR(T_max=20, eta_min=1e-5)",
    "weight_decay 1e-4 → 5e-4"
   ],
   "diff": [
    "# configs/train.yaml",
    "- scheduler: step",
    "+ scheduler: cosine",
    "+ warmup_epochs: 2",
    "+ eta_min: 1.0e-5",
    "- weight_decay: 1.0e-4",
    "+ weight_decay: 5.0e-4"
   ],
   "recipe": "数据配方与基线一致；仅调整优化器调度与正则项，用于单独验证训练策略的影响。",
   "risk": "提高权重衰减可能导致欠拟合；warmup 使有效训练步数减少。",
   "lesson": {
    "win": "warmup 与余弦退火组合使训练后期更平稳，可作为训练策略类实验的默认起点。",
    "lose": "调整学习率调度未超过当前最佳，说明当前瓶颈更可能来自数据或模型容量，而非优化过程。",
    "fail": "调度参数错误一般表现为训练损失不下降，应先检查 epoch 数与 scheduler 步进方式。"
   }
  },
  {
   "hyp": "几何图形尺寸跨度较大，3×3 卷积的感受野可能不足。计划把首层卷积核由 3×3 增大到 5×5，以覆盖大尺寸图形边缘，代价是参数量与单步计算量上升。",
   "changes": [
    "models/cnn.py：首层 Conv2d 的 kernel_size 3→5（padding=2 保持特征图尺寸）",
    "参数量预计增加约 18%，批大小 64→48 控制内存峰值",
    "其余卷积层与分类头保持不变"
   ],
   "diff": [
    "# models/cnn.py",
    "- Conv2d(3, 32, kernel_size=3, padding=1)",
    "+ Conv2d(3, 32, kernel_size=5, padding=2)",
    "# configs/train.yaml",
    "- batch_size: 64",
    "+ batch_size: 48"
   ],
   "recipe": "数据配方与基线一致；首层卷积核变大后单次前向更耗时，需关注延迟指标。",
   "risk": "参数量与计算量上升，可能推高推理延迟；更大卷积核在小样本上可能过拟合。",
   "lesson": {
    "win": "更大的首层感受野在几何图形任务上带来了准确率提升，但延迟代价需要结合约束评估。",
    "lose": "增大卷积核未超过当前最佳且增加了延迟，说明当前瓶颈不在首层感受野。",
    "fail": "卷积核与 padding 不匹配会导致特征图尺寸错误，替换结构时应先做形状断言。"
   }
  },
  {
   "hyp": "小批大小下 BatchNorm 的统计量噪声较大，近期验证结果波动明显。协调者计划改用 GroupNorm(4) 以消除批统计量影响，同时增大批大小提高 CPU 吞吐，并相应提高学习率。",
   "changes": [
    "models/cnn.py：BatchNorm2d → GroupNorm(4)",
    "批大小 64→128，学习率 1e-3→1.5e-3 以补偿批大小变化",
    "Dropout 0.2→0.1，避免与归一化改动叠加造成欠拟合"
   ],
   "diff": [
    "# models/cnn.py",
    "- nn.BatchNorm2d(c)",
    "+ nn.GroupNorm(4, c)",
    "# configs/train.yaml",
    "- batch_size: 64",
    "+ batch_size: 128",
    "- lr: 1.0e-3",
    "+ lr: 1.5e-3",
    "- dropout: 0.2",
    "+ dropout: 0.1"
   ],
   "recipe": "数据配方与基线一致；BatchNorm 校准数据保留，GroupNorm 无需校准。",
   "risk": "归一化方式变化会改变优化轨迹，前三轮结果可能不稳定。",
   "lesson": {
    "win": "GroupNorm 在当前批大小与 CPU 环境下更稳定，可作为归一化层的可选方案。",
    "lose": "替换归一化层未带来超过最佳的收益，说明批统计量噪声不是主要瓶颈。",
    "fail": "归一化层参数配置错误可能直接导致运行时异常，应先做单 batch 前向验证。"
   }
  },
  {
   "hyp": "混淆矩阵显示三角形与多边形两类的召回率明显偏低。计划通过加权采样与 Focal Loss 提高少数类在损失中的权重，预期 F1 的提升幅度高于 Accuracy。",
   "changes": [
    "data/sampler.py：启用 WeightedRandomSampler，类别权重 [1.0, 1.0, 1.8, 1.8]",
    "损失函数：CrossEntropy → FocalLoss(γ=1.5)",
    "不改变数据增强配方与网络结构"
   ],
   "diff": [
    "# data/sampler.py",
    "+ weights = [1.0, 1.0, 1.8, 1.8]",
    "+ sampler = WeightedRandomSampler(weights, num_samples=9600)",
    "# train.py",
    "- criterion = CrossEntropyLoss()",
    "+ criterion = FocalLoss(gamma=1.5)"
   ],
   "recipe": "训练集采用类别加权采样，少数类采样概率约为多数类的 1.8 倍；验证集分布保持不变。",
   "risk": "重采样可能使多数类性能下降，F1 改善但 Accuracy 不一定同步提升。",
   "lesson": {
    "win": "类别加权与 Focal Loss 有效改善了少数类召回，F1 提升比 Accuracy 更明显，可作为类别不平衡场景的经验。",
    "lose": "加权策略未超过当前最佳，说明错例并非主要由类别不平衡造成，需回到特征或数据质量排查。",
    "fail": "类别权重维度与类别数不一致会触发损失计算异常，应先校验标签映射。"
   }
  }
 ],
 [
  {
   "hyp": "当前仅使用时域 L1 损失，对高频细节和相位约束不足。协调者计划引入多分辨率 STFT 频谱损失，希望提升 PESQ 与 STOI，同时保持 RTF 不超过目标上限。",
   "changes": [
    "losses/enhance.py：总损失 = 0.6×L1 + 0.4×多分辨率 STFT 损失",
    "STFT 分辨率 [256, 512, 1024]，hop [64, 128, 256]",
    "训练轮数 20→24，保持推理图与模型结构不变"
   ],
   "diff": [
    "# losses/enhance.py",
    "- loss = l1_loss(pred, clean)",
    "+ loss = 0.6*l1_loss(pred, clean) + 0.4*mrstft_loss(pred, clean)",
    "+ fft_sizes = [256, 512, 1024]",
    "+ hop_sizes = [64, 128, 256]"
   ],
   "recipe": "数据混合与基线一致；频谱损失在 16 kHz 单声道片段上逐帧计算，不改变输入输出采样率。",
   "risk": "频谱损失权重过高可能带来相位失真或听感金属音；训练成本上升。",
   "lesson": {
    "win": "多分辨率频谱损失对 PESQ 与 STOI 均有正向作用，是声学增强任务中值得保留的基础组件。",
    "lose": "频谱损失未超过当前最佳，可能是权重偏高或损失尺度未归一化，后续应做权重扫描。",
    "fail": "STFT 参数与模型帧长不匹配会引发张量形状错误，应先做单样本前向校验。"
   }
  },
  {
   "hyp": "流式推理的算法延迟中 STFT 窗长占比较大。计划把分析窗由 1024 点缩短到 512 点（32 ms）、帧移 8 ms，减少缓冲与计算量，观察语音质量能否保持。",
   "changes": [
    "audio/stft.py：win_length 1024→512，hop_length 256→128",
    "保持 Hann 窗与 n_fft 512，帧移与模型输入帧率重新对齐",
    "前端特征维度变化，模型输入层做对应适配"
   ],
   "diff": [
    "# audio/stft.py",
    "- win_length = 1024",
    "+ win_length = 512",
    "- hop_length = 256",
    "+ hop_length = 128",
    "# configs/model.yaml",
    "- n_fft: 1024",
    "+ n_fft: 512"
   ],
   "recipe": "数据配方与基线一致；STFT 参数变化仅影响前端特征提取，不改变训练/验证/测试划分。",
   "risk": "窗长缩短会降低频率分辨率，可能影响低频噪声抑制与 PESQ。",
   "lesson": {
    "win": "缩短窗长可以明显降低算法延迟，但需要在频率分辨率与语音质量之间权衡。",
    "lose": "窗长调整未超过当前最佳，说明频率分辨率损失抵消了延迟收益，需寻找折中参数。",
    "fail": "帧移与窗长不满足重叠条件会引发重构错误，应校验 STFT/iSTFT 参数对。"
   }
  },
  {
   "hyp": "验证结果显示多人说话与键盘噪声场景 PESQ 明显偏低。协调者计划扩充噪声库并调整 SNR 采样分布，提高低信噪比与多人说话样本占比，提升跨噪声类型泛化。",
   "changes": [
    "data/mix.py：噪声库 4→7 类，新增键盘、多人说话、空调噪声",
    "SNR 采样范围 [-10, 10] → [-10, 5] dB，低信噪比样本占比提高",
    "多人说话样本比例 12%→25%"
   ],
   "diff": [
    "# data/mix.py",
    "+ noise_sets += [\"keyboard\", \"babble\", \"aircon\"]",
    "- snr_range = (-10, 10)",
    "+ snr_range = (-10, 5)",
    "- babble_ratio = 0.12",
    "+ babble_ratio = 0.25"
   ],
   "recipe": "噪声混合配方：7 类噪声，SNR −10~5 dB，多人说话占 25%；干净语音与含噪混合按 40:60 组织训练批次。",
   "risk": "低信噪比样本增加可能拉低整体 PESQ 均值；训练分布偏移过大也会影响高 SNR 场景。",
   "lesson": {
    "win": "扩展噪声类型并提高低 SNR 占比可以改善跨噪声泛化，尤其对多人说话场景有效。",
    "lose": "噪声混合策略未超过当前最佳，说明验证集瓶颈不在噪声类型覆盖，或低 SNR 样本过多稀释了训练信号。",
    "fail": "噪声库路径缺失或长度不一致会导致数据加载失败，应校验清单文件。"
   }
  },
  {
   "hyp": "幅度谱估计已接近现有方案上限，PESQ 提升放缓。前期经验提示相位信息可能是瓶颈，计划在主干网络后增加相位修正分支，尝试以较小的参数代价进一步改善感知质量。",
   "changes": [
    "models/enhance.py：输出头新增相位修正分支 phase_delta（tanh 约束）",
    "losses/enhance.py：增加 phase loss（权重 0.1），在复数谱重建后计算",
    "参数量增加约 12%，RTF 可能上升"
   ],
   "diff": [
    "# models/enhance.py",
    "+ phase_head = nn.Sequential(nn.Conv1d(128, 64, 1), nn.Tanh())",
    "# losses/enhance.py",
    "+ loss += 0.1 * phase_loss(pred_phase, clean_phase)"
   ],
   "recipe": "数据配方与基线一致；相位分支使用同一批含噪/干净配对数据训练，不额外引入相位标注。",
   "risk": "相位估计不稳定可能带来伪影，且增加推理耗时。",
   "lesson": {
    "win": "相位修正分支对 PESQ 有一定改善，但需关注 RTF 与听感；可作为质量优先场景的候选。",
    "lose": "相位重建未超过当前最佳，说明相位误差不是当前主要瓶颈，或分支训练不充分。",
    "fail": "复数谱维度不匹配会导致相位损失计算失败，应先对齐幅度与相位张量形状。"
   }
  },
  {
   "hyp": "纯频域优化在试听中偶有金属感。协调者计划在频谱损失之外加入时域 L1 与 SI-SDR 约束，使客观指标与主观听感更一致。",
   "changes": [
    "losses/enhance.py：总损失增加时域 L1（0.3）与 SI-SDR（0.2）",
    "多分辨率 STFT 权重 0.7→0.5",
    "模型结构与推理路径保持不变"
   ],
   "diff": [
    "# losses/enhance.py",
    "- loss = 0.7*mrstft_loss(pred, clean)",
    "+ loss = 0.5*mrstft_loss(pred, clean) + 0.3*l1_loss(pred, clean) + 0.2*si_sdr_loss(pred, clean)"
   ],
   "recipe": "数据混合配方与基线一致；损失在时域与频域联合计算，不改变训练样本组成。",
   "risk": "损失权重需要平衡，时域约束过强可能牺牲部分频谱指标。",
   "lesson": {
    "win": "时域与频域联合约束能够兼顾指标和听感，是后续提升主观质量的可行方向。",
    "lose": "时域约束未超过当前最佳，可能是权重配比失衡，需重新扫描损失权重。",
    "fail": "时域与频域张量长度不一致会导致损失报错，应先统一输出长度。"
   }
  },
  {
   "hyp": "当前模型上下文仅 2 帧，长尾混响与多人说话场景的可懂度不足。计划将上下文扩展到 4 帧并增宽 GRU，牺牲部分 RTF 换取 STOI 提升，需要重点监控延迟约束。",
   "changes": [
    "configs/model.yaml：context_frames 2→4，gru_hidden 128→160",
    "帧移保持 8 ms，流式缓冲增加约 16 ms",
    "学习率 2e-4→1.5e-4 以稳定训练"
   ],
   "diff": [
    "# configs/model.yaml",
    "- context_frames: 2",
    "+ context_frames: 4",
    "- gru_hidden: 128",
    "+ gru_hidden: 160",
    "# configs/train.yaml",
    "- lr: 2.0e-4",
    "+ lr: 1.5e-4"
   ],
   "recipe": "数据配方与基线一致；上下文扩展只改变模型输入窗口，不改变标注与混合方式。",
   "risk": "上下文增加会抬高算法延迟与 RTF，可能触碰实时性约束。",
   "lesson": {
    "win": "更长上下文能改善可懂度，但延迟代价明显；适合作为延迟约束宽松时的优化方向。",
    "lose": "扩展上下文未超过当前最佳，说明可懂度瓶颈不在上下文长度，或延迟代价不合理。",
    "fail": "上下文帧数与输入维度不一致会导致形状错误，应先检查滑窗实现。"
   }
  }
 ]
]

ERRORS = [
 "RuntimeError: [enforce fail at alloc_cpu.cpp:114] DefaultCPUAllocator: 无法分配 2.1 GB 内存（剩余 0.3 GB）。",
 "RuntimeError: Loss 变为 NaN（epoch 7, step 412），训练已自动中止。",
 "TimeoutError: 单次实验超过 30 分钟上限（完成 11/24 epoch），调度器回收进程。",
 "FileNotFoundError: 数据分片 shard-03 校验失败（sha256 不匹配），拒绝加载。"
]

# 通用领域（domain=2）：图像/声学之外的其他研究任务使用通用方向与示例内容
DIRS.append([
 {
  "hyp": "训练样本多样性不足，模型容易记住固定样本分布。计划在不改变模型结构与推理耗时的前提下加强数据增强，并小比例启用混合样本。",
  "changes": [
   "train.py：增强强度 0.5 → 0.8，新增随机裁剪与翻转",
   "对 50% 的批次启用 Mixup（α=0.2），其余批次保持原样",
   "训练轮数由 20 增至 24，以匹配更复杂的增强分布"
  ],
  "diff": [
   "# train.py",
   "- augment_strength = 0.5",
   "+ augment_strength = 0.8",
   "+ mixup_alpha = 0.2   # p=0.5 batch",
   "- epochs = 20",
   "+ epochs = 24"
  ],
  "recipe": "数据配方：增强强度 0.8 + Mixup α=0.2（仅 50% 批次）；验证与测试集保持固定。",
  "risk": "增强过强可能导致欠拟合，验证指标前 5 个 epoch 可能低于基线。",
  "lesson": {
   "win": "在当前数据规模下，更强数据增强与混合样本组合能带来稳定提升，可作为后续组合优化的候选组件。",
   "lose": "单独加强数据增强未能超过当前最佳，可能存在增强过强或与现有正则叠加的问题，后续需降低强度再试。",
   "fail": "增强配置未引发执行失败；若失败应优先检查数据读取与批处理维度。"
  }
 },
 {
  "hyp": "最近多次实验后期收敛出现震荡，怀疑学习率调度与当前批大小不匹配。改为线性 warmup 加余弦退火，并提高权重衰减，观察训练稳定性是否改善。",
  "changes": [
   "新增 warmup 2 个 epoch，峰值学习率保持不变",
   "scheduler：StepLR → CosineAnnealingLR(T_max=20, eta_min=1e-5)",
   "weight_decay 1e-4 → 5e-4"
  ],
  "diff": [
   "# train.py",
   "+ warmup_epochs = 2",
   "- scheduler = StepLR(optimizer, step_size=10, gamma=0.5)",
   "+ scheduler = CosineAnnealingLR(optimizer, T_max=20, eta_min=1e-5)",
   "- weight_decay = 1e-4",
   "+ weight_decay = 5e-4"
  ],
  "recipe": "数据配方不变；仅调整优化器调度与权重衰减，随机种子保持不变。",
  "risk": "warmup 过短可能仍不稳定，余弦退火末期学习率过低会拖慢收敛。",
  "lesson": {
   "win": "warmup 配合余弦退火能稳定后期收敛并小幅提升主指标，可作为默认调度策略。",
   "lose": "该调度未超过当前最佳，说明瓶颈不在学习率安排，或 warmup 轮数需要按数据规模调整。",
   "fail": "调度器参数与优化器状态不兼容会导致恢复训练失败，应检查 checkpoint 中的 scheduler 状态。"
  }
 },
 {
  "hyp": "当前模型容量与任务规模不匹配：隐藏层宽度偏小，表达能力受限。计划适度加宽隐藏层并增加一层归一化，观察主指标能否提升。",
  "changes": [
   "model.py：隐藏层宽度 256 → 320，新增一层 LayerNorm",
   "输出层前加入 dropout 0.1 以稳定训练",
   "批大小 64 → 48，学习率按比例下调 20%"
  ],
  "diff": [
   "# model.py",
   "- hidden_size = 256",
   "+ hidden_size = 320",
   "+ self.norm = nn.LayerNorm(hidden_size)",
   "# train.py",
   "- batch_size = 64",
   "+ batch_size = 48"
  ],
  "recipe": "数据配方不变；模型容量增大后同步降低批大小与学习率，其余训练配置沿用基线。",
  "risk": "参数量增加会抬高显存占用与推理耗时；若收益不足应回退原宽度。",
  "lesson": {
   "win": "适度加宽模型并配合归一化可提升主指标，但需关注耗时与显存代价。",
   "lose": "加宽模型未超过当前最佳，说明当前数据规模下容量不是主要瓶颈，后续应优先优化数据与训练策略。",
   "fail": "维度不匹配或显存不足会导致启动失败，应回退到上一个可用结构并检查输出层维度。"
  }
 },
 {
  "hyp": "损失函数对困难样本关注不足，简单样本主导了梯度。计划引入 Focal 加权并提高困难样本权重，观察主指标与次指标是否同步改善。",
  "changes": [
   "loss.py：CrossEntropy → Focal Loss（γ=1.5）",
   "按类别频率设置样本权重，困难样本权重 ×1.5",
   "训练轮数保持不变，仅调整损失函数"
  ],
  "diff": [
   "# loss.py",
   "- criterion = nn.CrossEntropyLoss()",
   "+ criterion = FocalLoss(gamma=1.5, alpha=class_weights)",
   "+ hard_sample_weight = 1.5"
  ],
  "recipe": "数据配方不变；仅替换损失函数与样本权重，验证与测试集保持固定。",
  "risk": "Focal 损失对噪声标签更敏感，可能导致次指标下降或收敛变慢。",
  "lesson": {
   "win": "Focal 加权能提升困难样本的学习效果，主次指标同步改善，可作为损失函数方向的基线。",
   "lose": "替换损失函数未超过当前最佳，说明困难样本比例有限或 γ 取值过大，后续可降低 γ 复验。",
   "fail": "类别权重维度与输出类别数不一致会触发形状错误，应先检查类别映射。"
  }
 },
 {
  "hyp": "训练集与验证集指标差距扩大，存在过拟合迹象。计划加强正则化（dropout、权重衰减、标签平滑），观察泛化指标是否改善。",
  "changes": [
   "train.py：dropout 0.1 → 0.2，weight_decay 1e-4 → 3e-4",
   "启用标签平滑 label_smoothing=0.1",
   "早停耐心值 5 → 8，避免过早终止"
  ],
  "diff": [
   "# train.py",
   "- dropout = 0.1",
   "+ dropout = 0.2",
   "- weight_decay = 1e-4",
   "+ weight_decay = 3e-4",
   "+ label_smoothing = 0.1"
  ],
  "recipe": "数据配方不变；仅调整正则化强度，验证集与测试集保持固定。",
  "risk": "正则化过强可能导致欠拟合，训练前期指标偏低。",
  "lesson": {
   "win": "加强正则化缩小了训练/验证差距并提升泛化指标，可作为过拟合场景的首选方向。",
   "lose": "加强正则化未超过当前最佳，说明过拟合不是主要矛盾或强度过高导致欠拟合。",
   "fail": "标签平滑与损失函数实现不匹配会报错，应确认所用损失支持 label_smoothing 参数。"
  }
 },
 {
  "hyp": "当前批大小与梯度累积设置导致梯度噪声偏大，训练曲线抖动。计划增大有效批大小并启用梯度累积，观察收敛稳定性与主指标。",
  "changes": [
   "batch_size 64 → 32，grad_accum_steps 1 → 2（有效批大小不变）",
   "启用梯度裁剪 max_norm=1.0",
   "早停耐心值 5 → 8"
  ],
  "diff": [
   "# train.py",
   "- batch_size = 64",
   "+ batch_size = 32",
   "+ grad_accum_steps = 2",
   "+ clip_grad_norm = 1.0"
  ],
  "recipe": "数据配方不变；仅调整批大小、梯度累积与梯度裁剪，学习率保持不变。",
  "risk": "梯度累积会增加单步耗时；若实现有误会改变有效学习率。",
  "lesson": {
   "win": "梯度累积配合梯度裁剪能稳定训练并提升主指标，且显存占用更低，适合作为资源受限场景的默认策略。",
   "lose": "调整批大小与梯度累积未超过当前最佳，说明当前训练噪声不是主要瓶颈。",
   "fail": "梯度累积未在反向传播前清零会导致梯度异常，应检查优化器 step 与 zero_grad 的调用时机。"
  }
 }
])

