using System.Diagnostics;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.AspNetCore.Http;
using Zagent.Core.Manager;
using Zagent.Shared.Manager;

namespace Zagent.Core.Dashboard;

/// <summary>
/// Owner-authenticated source-update check/apply for the dashboard.
///
/// This is NOT the Core-executable self-update in DashboardCoreSelfUpdate:
/// that mechanism only replaces Zagent.Core.exe from a pre-staged candidate.
/// Source updates instead compare the installed commit (INSTALLED_VERSION.json)
/// with origin/zagent-v1 in the owner's local source checkout, and — only
/// after the owner clicks "Update &amp; Install" — hand the full
/// test + validate + publish + deploy pipeline to the independent Python
/// worker in maintenance/source_update.py. Nothing is pulled, built, or
/// deployed by the check itself, and nothing is auto-updated.
/// </summary>
public static class DashboardSourceUpdates
{
    public sealed record SourceUpdateRequest(string UpdateId, string ExpectedLatestCommit);

    private const string Branch = "zagent-v1";
    private const string DocumentedSourceRoot = @"D:\3-Ikbalzohr\Agent\phyton_zagent_multiplatform";

    public static void MapSourceUpdates(this WebApplication app, ManagerCoreHost runtime, DashboardOptions options)
    {
        const string api = "/api/management/v1/source-updates";

        app.MapGet(api + "/check", (HttpContext ctx) =>
        {
            var root = Path.GetFullPath(runtime.Options.ZagentRoot);
            var data = Path.GetFullPath(runtime.Options.DataRoot);
            var installed = ReadInstalledVersion(root);
            var source = ResolveSourceRoot(data);
            if (source is null)
                return Results.Conflict(new { code = "SOURCE_NOT_FOUND" });

            var fetch = RunGit(source, ["fetch", "origin"], TimeSpan.FromSeconds(60));
            if (fetch is null || fetch.Value.ExitCode != 0)
                return Results.StatusCode(503);
            var local = RunGit(source, ["rev-parse", "HEAD"], TimeSpan.FromSeconds(30));
            var latest = RunGit(source, ["rev-parse", "origin/" + Branch], TimeSpan.FromSeconds(30));
            if (local is null || latest is null || local.Value.ExitCode != 0 || latest.Value.ExitCode != 0 ||
                !ValidSha40(local.Value.Stdout) || !ValidSha40(latest.Value.Stdout))
                return Results.StatusCode(503);
            // Compare against the installed commit when it is known, so
            // behind_count, changed_files and commits describe what the
            // installed build is missing -- not what the (already
            // up-to-date) source checkout is missing. Fall back to HEAD
            // when the installed commit is unknown or not present locally.
            var baseRef = installed is not null && ValidSha40(installed) ? installed : "HEAD";
            var behind = RunGit(source, ["rev-list", "--count", baseRef + "..origin/" + Branch], TimeSpan.FromSeconds(30));
            var changed = RunGit(source, ["diff", "--name-only", baseRef + "...origin/" + Branch], TimeSpan.FromSeconds(30));
            var commits = RunGit(source, ["log", "--oneline", "-50", baseRef + "..origin/" + Branch], TimeSpan.FromSeconds(30));
            if (behind is null || changed is null || commits is null ||
                behind.Value.ExitCode != 0 || changed.Value.ExitCode != 0 || commits.Value.ExitCode != 0)
            {
                // The installed commit may not exist in this checkout
                // (shallow clone, rewritten history); retry from HEAD.
                behind = RunGit(source, ["rev-list", "--count", "HEAD..origin/" + Branch], TimeSpan.FromSeconds(30));
                changed = RunGit(source, ["diff", "--name-only", "HEAD...origin/" + Branch], TimeSpan.FromSeconds(30));
                commits = RunGit(source, ["log", "--oneline", "-50", "HEAD..origin/" + Branch], TimeSpan.FromSeconds(30));
                if (behind is null || changed is null || commits is null ||
                    behind.Value.ExitCode != 0 || changed.Value.ExitCode != 0 || commits.Value.ExitCode != 0)
                    return Results.StatusCode(503);
            }
            if (!int.TryParse(behind.Value.Stdout, out var behindCount))
                return Results.StatusCode(503);

            var latestCommit = latest.Value.Stdout;
            var updateAvailable = installed is null
                ? behindCount > 0
                : !string.Equals(latestCommit, installed, StringComparison.OrdinalIgnoreCase);
            return Results.Ok(new
            {
                installed_commit = installed,
                source_head = local.Value.Stdout,
                latest_commit = latestCommit,
                branch = Branch,
                behind_count = behindCount,
                update_available = updateAvailable,
                changed_files = SplitLines(changed.Value.Stdout),
                commits = SplitLines(commits.Value.Stdout),
                source_root = source,
            });
        }).RequireAuthorization("Administrator");

        app.MapGet(api + "/{id}", (string id) => {
            if (!ValidId(id)) return Results.BadRequest();
            var result = Path.Combine(runtime.Options.DataRoot, "source-updates", "results", id + ".json");
            if (!File.Exists(result)) return Results.NotFound();
            try
            {
                var bytes = File.ReadAllBytes(result);
                if (bytes.Length is < 2 or > 16_384) return Results.StatusCode(503);
                using var parsed = JsonDocument.Parse(bytes);
                return Results.Ok(parsed.RootElement.Clone());
            }
            catch { return Results.StatusCode(503); }
        }).RequireAuthorization("Administrator");

        app.MapPost(api + "/apply", async (SourceUpdateRequest request, HttpContext ctx) => {
            if (!ValidId(request.UpdateId) || !ValidSha40(request.ExpectedLatestCommit))
                return Results.BadRequest(new { code = "UPDATE_REQUEST_INVALID" });

            var root = Path.GetFullPath(runtime.Options.ZagentRoot);
            var data = Path.GetFullPath(runtime.Options.DataRoot);
            var source = ResolveSourceRoot(data);
            var status = Path.Combine(data, "source-updates", "results", request.UpdateId + ".json");
            var backup = Path.Combine(data, "source-updates", "backups", request.UpdateId);
            var python = Path.Combine(root, "agents", "tunnel", "runtime", "python", "python.exe");
            var worker = Path.Combine(root, "maintenance", "source_update.py");
            var core = Path.Combine(root, "Zagent.Core.exe");
            var launcher = Path.Combine(root, "Zagent.Launcher.exe");
            var manifest = Path.Combine(root, "payload-manifest.json");

            // Explicit installed-product and source-checkout preflight.
            if (source is null || !File.Exists(python) || !File.Exists(worker) ||
                !File.Exists(core) || !File.Exists(launcher) || !File.Exists(manifest) ||
                File.Exists(status) || Directory.Exists(backup))
                return Results.Conflict(new { code = "UPDATE_STAGING_OR_RUNTIME_INVALID" });

            // Re-check the remote head at apply time: the commit the owner
            // approved must still be the remote head, otherwise fail closed.
            var fetch = RunGit(source, ["fetch", "origin"], TimeSpan.FromSeconds(60));
            var latest = fetch is not null && fetch.Value.ExitCode == 0
                ? RunGit(source, ["rev-parse", "origin/" + Branch], TimeSpan.FromSeconds(30))
                : null;
            if (latest is null || latest.Value.ExitCode != 0 ||
                !string.Equals(latest.Value.Stdout, request.ExpectedLatestCommit, StringComparison.OrdinalIgnoreCase))
                return Results.Conflict(new { code = "SOURCE_LATEST_CHANGED" });

            // Do not interrupt a durable job to update. Read Core's own
            // management snapshot; unknown status means fail closed.
            try
            {
                var response = await new ManagementReadCache(runtime.ControlService).ReadAsync(
                    "monitoring.snapshot", new ManagerRefreshRequest(true, 100), ctx.RequestAborted);
                if (!response.Success || response.Result is not { } snapshot ||
                    !snapshot.TryGetProperty("tasks", out var jobs))
                    return Results.StatusCode(503);
                foreach (var job in jobs.EnumerateArray())
                {
                    if (!job.TryGetProperty("state", out var state)) continue;
                    if (state.GetString() is "accepted" or "queued" or "running" or
                        "waiting_capacity" or "waiting_lock" or "cancelling" or "recovering")
                        return Results.Conflict(new { code = "SOURCE_UPDATE_ACTIVE_JOBS" });
                }
            }
            catch { return Results.StatusCode(503); }

            // Start the updater as an independent Windows owner process.
            // No cmd.exe, shell execution, global PATH or token forwarding.
            // The worker owns git pull, tests, validation, publish, deploy,
            // restart and rollback after Core exits; see maintenance/source_update.py.
            try
            {
                var process = new ProcessStartInfo(python) {
                    WorkingDirectory = root,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                };
                foreach (var argument in new[] { worker, "worker", root, data, source, request.UpdateId,
                         request.ExpectedLatestCommit, Environment.ProcessId.ToString(System.Globalization.CultureInfo.InvariantCulture),
                         "--health-port", options.Origin.Port.ToString(System.Globalization.CultureInfo.InvariantCulture) })
                    process.ArgumentList.Add(argument);
                foreach (var key in process.Environment.Keys.ToArray())
                    if (key.StartsWith("ZAGENT_INTERNAL_", StringComparison.OrdinalIgnoreCase) ||
                        key.StartsWith("ZAGENT_PLUGIN_", StringComparison.OrdinalIgnoreCase))
                        process.Environment.Remove(key);
                using var child = Process.Start(process);
                if (child is null) return Results.StatusCode(503);
                var updaterPid = child.Id;
                runtime.ControlService.Logs.Write("INFO", "SourceUpdate", "source.update.accepted",
                    "updateId=" + request.UpdateId + " workerPid=" + updaterPid +
                    " latest=" + request.ExpectedLatestCommit);
                ctx.Response.OnCompleted(() => {
                    runtime.ControlService.Shutdown.Request();
                    return Task.CompletedTask;
                });
                return Results.Accepted(api + "/" + request.UpdateId,
                    new { updateId = request.UpdateId, state = "worker_started", workerPid = updaterPid,
                          note = "Independent worker owns pull, tests, validation, publish, deploy, restart and rollback after Core exits." });
            }
            catch { return Results.StatusCode(503); }
        }).RequireAuthorization("Administrator").RequireRateLimiting("commands");
    }

    /// <summary>Installed commit from INSTALLED_VERSION.json, or null when unknown.</summary>
    private static string? ReadInstalledVersion(string installRoot)
    {
        try
        {
            var path = Path.Combine(installRoot, "INSTALLED_VERSION.json");
            if (!File.Exists(path)) return null;
            using var parsed = JsonDocument.Parse(File.ReadAllBytes(path));
            if (parsed.RootElement.ValueKind != JsonValueKind.Object) return null;
            if (!parsed.RootElement.TryGetProperty("installed_commit", out var commit)) return null;
            var value = commit.GetString();
            return ValidSha40(value) ? value : null;
        }
        catch { return null; }
    }

    /// <summary>
    /// Resolve the owner's local source checkout, in order:
    /// ZAGENT_SOURCE_ROOT, data/config/source-checkout.json, then the
    /// documented default path. A checkout counts only if it has a .git
    /// directory. Returns null when none is found — the caller fails closed.
    /// </summary>
    private static string? ResolveSourceRoot(string dataRoot)
    {
        var env = Environment.GetEnvironmentVariable("ZAGENT_SOURCE_ROOT");
        if (IsGitCheckout(env)) return Path.GetFullPath(env!);
        try
        {
            var config = Path.Combine(dataRoot, "config", "source-checkout.json");
            if (File.Exists(config))
            {
                using var parsed = JsonDocument.Parse(File.ReadAllBytes(config));
                if (parsed.RootElement.ValueKind == JsonValueKind.Object &&
                    parsed.RootElement.TryGetProperty("source_root", out var root) &&
                    IsGitCheckout(root.GetString()))
                    return Path.GetFullPath(root.GetString()!);
            }
        }
        catch { /* fall through to the documented default */ }
        if (IsGitCheckout(DocumentedSourceRoot)) return DocumentedSourceRoot;
        return null;
    }

    private static bool IsGitCheckout(string? path) =>
        !string.IsNullOrWhiteSpace(path) &&
        Directory.Exists(path) && Directory.Exists(Path.Combine(path, ".git"));

    private static string[] SplitLines(string text) =>
        text.Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries);

    /// <summary>Run git with an argument list (no shell) and return exit code + stdout, or null on timeout/failure to start.</summary>
    private static (int ExitCode, string Stdout)? RunGit(string workingDirectory, string[] args, TimeSpan timeout)
    {
        try
        {
            var start = new ProcessStartInfo("git") {
                WorkingDirectory = workingDirectory,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
            };
            foreach (var argument in args) start.ArgumentList.Add(argument);
            using var process = Process.Start(start);
            if (process is null) return null;
            var stdout = process.StandardOutput.ReadToEndAsync();
            var stderr = process.StandardError.ReadToEndAsync();
            if (!process.WaitForExit((int)timeout.TotalMilliseconds)) { try { process.Kill(); } catch { } return null; }
            Task.WaitAll([stdout, stderr]);
            return (process.ExitCode, stdout.Result.Trim());
        }
        catch { return null; }
    }

    private static bool ValidId(string? value) => value is not null &&
        Regex.IsMatch(value, @"\A[A-Za-z0-9_-]{8,60}\z", RegexOptions.CultureInvariant);
    private static bool ValidSha40(string? value) => value is not null &&
        Regex.IsMatch(value, @"\A[a-fA-F0-9]{40}\z", RegexOptions.CultureInvariant);
}
