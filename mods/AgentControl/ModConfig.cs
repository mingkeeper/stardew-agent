using StardewModdingAPI;

namespace AgentControl;

/// <summary>桥的本地配置；包含监听端口、目标格上限和接管键。</summary>
internal sealed class ModConfig
{
    /// <summary>回环监听端口。</summary>
    public int Port { get; set; } = 10783;

    /// <summary>单次观测允许的定点目标格数量上限。</summary>
    public int MaxTargets { get; set; } = 64;

    public SButton TakeoverButton { get; set; } = SButton.F8;
}
