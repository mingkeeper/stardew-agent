using StardewModdingAPI;

namespace AgentControl;

/// <summary>桥的本地配置；只影响监听端口与目标格上限，不改变只读语义。</summary>
internal sealed class ModConfig
{
    /// <summary>回环监听端口。</summary>
    public int Port { get; set; } = 10783;

    /// <summary>单次观测允许的定点目标格数量上限。</summary>
    public int MaxTargets { get; set; } = 64;
}
