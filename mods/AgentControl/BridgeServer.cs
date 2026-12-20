using System.Net;
using System.Net.Sockets;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using StardewModdingAPI;

namespace AgentControl;

/// <summary>
/// 回环 TCP 服务。
///
/// 线程分工：监听与读写全部在后台任务里；真正的游戏数据采样由 <see cref="ModEntry"/>
/// 在每次 <c>UpdateTicked</c> 中取一条待处理请求、在同一次更新里采齐，然后只把响应
/// 对象交回本类，由后台任务序列化并写回。游戏线程不做 socket 收发，也不做 JSON。
/// </summary>
internal sealed class BridgeServer : IDisposable
{
    private const int MaxRequestBytes = 8192;

    private readonly IMonitor monitor;
    private readonly Func<JObject, Task<object>> sampleAsync;
    private readonly int maxTargets;
    private readonly TcpListener listener;
    private readonly CancellationTokenSource stopping = new();
    private readonly Task acceptLoop;

    public BridgeServer(IMonitor monitor, int port, int maxTargets, Func<JObject, Task<object>> sampleAsync)
    {
        this.monitor = monitor;
        this.maxTargets = maxTargets;
        this.sampleAsync = sampleAsync;
        this.listener = new TcpListener(IPAddress.Loopback, port);
        this.Build = $"AgentControl {typeof(BridgeServer).Assembly.GetName().Version?.ToString(3) ?? "0.1.0"}";
        try
        {
            this.listener.Start();
        }
        catch (SocketException error)
        {
            this.monitor.Log(
                $"AgentControl 无法监听 127.0.0.1:{port}（{error.SocketErrorCode}）。"
                + "端口可能被 StarDojo 模组或其它程序占用，请修改 config.json 的 Port 后重启游戏。",
                LogLevel.Error
            );
            throw;
        }

        this.acceptLoop = Task.Run(this.AcceptLoopAsync);
        this.monitor.Log($"AgentControl 桥监听 127.0.0.1:{port}（{this.Build}）", LogLevel.Info);
    }

    /// <summary>桥构建标识，随响应一起返回。</summary>
    public string Build { get; }

    private async Task AcceptLoopAsync()
    {
        while (!this.stopping.IsCancellationRequested)
        {
            TcpClient client;
            try
            {
                client = await this.listener.AcceptTcpClientAsync(this.stopping.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException)
            {
                return;
            }
            catch (SocketException error)
            {
                this.monitor.Log($"AgentControl 接受连接失败：{error.Message}", LogLevel.Warn);
                continue;
            }

            _ = Task.Run(() => this.HandleClientAsync(client));
        }
    }

    private async Task HandleClientAsync(TcpClient client)
    {
        using (client)
        {
            client.NoDelay = true;
            NetworkStream stream = client.GetStream();
            var buffer = new byte[MaxRequestBytes];
            var pending = new List<byte>();

            while (!this.stopping.IsCancellationRequested)
            {
                int read;
                try
                {
                    read = await stream.ReadAsync(buffer, this.stopping.Token).ConfigureAwait(false);
                }
                catch (OperationCanceledException)
                {
                    return;
                }
                catch (IOException)
                {
                    return;
                }

                if (read <= 0)
                    return;

                pending.AddRange(buffer.AsSpan(0, read).ToArray());
                if (pending.Count > MaxRequestBytes)
                {
                    await TryWriteAsync(stream, Error(null, "request_too_large", $"请求超过 {MaxRequestBytes} 字节")).ConfigureAwait(false);
                    return;
                }

                // 协议是一行一条 JSON 请求；半包留在 pending 里等下一次读取。
                while (true)
                {
                    int newline = pending.IndexOf((byte)'\n');
                    if (newline < 0)
                        break;
                    var line = Encoding.UTF8.GetString(pending.ToArray(), 0, newline).Trim();
                    pending.RemoveRange(0, newline + 1);
                    if (line.Length == 0)
                        continue;

                    object response = await this.DispatchAsync(line).ConfigureAwait(false);
                    if (!await TryWriteAsync(stream, response).ConfigureAwait(false))
                        return;
                }
            }
        }
    }

    private async Task<object> DispatchAsync(string line)
    {
        JObject request;
        try
        {
            request = JObject.Parse(line);
        }
        catch (JsonException error)
        {
            return Error(null, "invalid_request", $"请求不是合法 JSON：{error.Message}");
        }

        var op = request["op"]?.Type == JTokenType.String ? (string?)request["op"] : null;
        if (op is not ("observe" or "farm_snapshot" or "farm_details" or "crop_info" or "npc_info" or "exit_to_title" or IslandWalnuts.ObserveOp) && !Control.Supports(op))
            return Error(op, "unsupported_op", "未知的桥操作");

        if (op == "observe" && !this.HasValidTargets(request, out string targetError))
            return Error(op, "invalid_request", targetError);

        try
        {
            var sampled = await this.sampleAsync(request).ConfigureAwait(false);
            if (sampled is SampleFailure failure)
                return Error(op, failure.Reason, failure.Message, failure.Details);
            return sampled;
        }
        catch (TimeoutException)
        {
            return Error(op, "sample_timeout", "游戏线程在超时内没有完成采样（游戏可能正在过场或已退出）");
        }
        catch (Exception error)
        {
            this.monitor.Log($"AgentControl 采样异常：{error}", LogLevel.Error);
            return Error(op, "bridge_error", $"采样时发生异常：{error.GetType().Name}");
        }
    }

    private bool HasValidTargets(JObject request, out string error)
    {
        error = "";
        var targets = request["targets"];
        if (targets is null || targets.Type == JTokenType.Null)
            return true;
        if (targets.Type != JTokenType.Array)
        {
            error = "targets 必须是数组";
            return false;
        }
        if (targets.Count() > this.maxTargets)
        {
            error = $"targets 最多 {this.maxTargets} 个";
            return false;
        }
        foreach (var entry in targets)
        {
            if (entry is JArray pair && pair.Count == 2 && pair[0].Type == JTokenType.Integer && pair[1].Type == JTokenType.Integer)
                continue;
            if (entry is JObject obj
                && obj["x"]?.Type == JTokenType.Integer
                && obj["y"]?.Type == JTokenType.Integer
                && (obj["map_id"] is null || obj["map_id"]?.Type == JTokenType.String))
                continue;
            error = "每个 target 必须是 [x, y] 或 {map_id, x, y}";
            return false;
        }
        return true;
    }

    private static async Task<bool> TryWriteAsync(NetworkStream stream, object payload)
    {
        try
        {
            byte[] bytes = Encoding.UTF8.GetBytes(JsonConvert.SerializeObject(payload) + "\n");
            await stream.WriteAsync(bytes).ConfigureAwait(false);
            return true;
        }
        catch (IOException)
        {
            return false;
        }
        catch (ObjectDisposedException)
        {
            return false;
        }
    }

    private object Error(string? op, string reason, string message, object? details = null)
    {
        return new
        {
            schema = Protocol.SchemaVersion,
            op,
            ok = false,
            bridge = this.Build,
            error = reason,
            message,
            details,
        };
    }

    public void Dispose()
    {
        this.stopping.Cancel();
        try
        {
            this.listener.Stop();
        }
        catch (SocketException)
        {
            // 关闭时的 SocketException 无需处理。
        }

        this.acceptLoop.Wait(TimeSpan.FromSeconds(2));
        this.stopping.Dispose();
    }
}

/// <summary>采样失败的可分类结果；由游戏线程返回，后台线程负责回写。</summary>
internal sealed record SampleFailure(string Reason, string Message, object? Details = null);
