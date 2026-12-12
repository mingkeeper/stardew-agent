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

    /// <summary>专用隔离测试档目录的绝对路径。留空禁用返回标题。</summary>
    public string? ExitToTitleSavePath { get; set; }

    /// <summary>与隔离 MCP 进程的 STARDEW_MCP_CONTROL_OWNER 一致。</summary>
    public string? ExitToTitleControlOwner { get; set; }
}
