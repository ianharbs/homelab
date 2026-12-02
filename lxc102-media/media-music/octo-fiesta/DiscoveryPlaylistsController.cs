using System.Collections.Concurrent;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Xml.Linq;
using Microsoft.AspNetCore.Mvc;
using octo_fiesta.Models.Domain;
using octo_fiesta.Services;
using octo_fiesta.Services.Subsonic;

namespace octo_fiesta.Controllers;

/// <summary>
/// Homelab: playlists de descoberta feitas só de faixas externas (Deezer), que tocam por streaming
/// e só vão para a biblioteca quando favoritadas (star → download permanente, comportamento normal
/// do octo-fiesta). O serviço "descobertas" grava um JSON por playlist em DISCOVERY_PLAYLISTS_DIR;
/// aqui elas são acrescentadas ao getPlaylists do Navidrome e servidas no getPlaylist (id "dsc-...").
/// </summary>
[ApiController]
[Route("")]
public class DiscoveryPlaylistsController : ControllerBase
{
    private const string Prefix = "dsc-";
    private const string SubsonicNamespace = "http://subsonic.org/restapi";
    private static readonly string Dir =
        Environment.GetEnvironmentVariable("DISCOVERY_PLAYLISTS_DIR") ?? "/discovery";
    private static readonly ConcurrentDictionary<string, (Song Song, DateTime At)> SongCache = new();
    private static readonly SemaphoreSlim Gate = new(4);
    private static readonly TimeSpan CacheTtl = TimeSpan.FromHours(12);

    private readonly IMusicMetadataService _metadata;
    private readonly SubsonicRequestParser _parser;
    private readonly SubsonicResponseBuilder _builder;
    private readonly SubsonicProxyService _proxy;
    private readonly ILogger<DiscoveryPlaylistsController> _logger;

    public DiscoveryPlaylistsController(IMusicMetadataService metadata, SubsonicRequestParser parser,
        SubsonicResponseBuilder builder, SubsonicProxyService proxy, ILogger<DiscoveryPlaylistsController> logger)
    {
        _metadata = metadata;
        _parser = parser;
        _builder = builder;
        _proxy = proxy;
        _logger = logger;
    }

    private sealed record DiscTrack(string id, int duration);
    private sealed record DiscPlaylist(string id, string name, string? comment, DateTime updated,
        string? cover, List<DiscTrack> tracks);

    private static readonly JsonSerializerOptions JsonOpts = new() { PropertyNameCaseInsensitive = true };

    private List<DiscPlaylist> LoadAll()
    {
        var list = new List<DiscPlaylist>();
        if (!Directory.Exists(Dir)) return list;
        foreach (var file in Directory.GetFiles(Dir, Prefix + "*.json").OrderBy(f => f))
        {
            try
            {
                var p = JsonSerializer.Deserialize<DiscPlaylist>(System.IO.File.ReadAllText(file), JsonOpts);
                if (p != null && p.id.StartsWith(Prefix) && p.tracks.Count > 0) list.Add(p);
            }
            catch (Exception ex)
            {
                _logger.LogWarning(ex, "Discovery playlist {File} unreadable", file);
            }
        }
        return list;
    }

    private static Dictionary<string, object> Summary(DiscPlaylist p, string owner) => new()
    {
        ["id"] = p.id,
        ["name"] = p.name,
        ["comment"] = p.comment ?? "",
        ["owner"] = owner,
        ["public"] = true,
        ["readonly"] = true,
        ["songCount"] = p.tracks.Count,
        ["duration"] = p.tracks.Sum(t => t.duration),
        ["created"] = p.updated.ToUniversalTime().ToString("o"),
        ["changed"] = p.updated.ToUniversalTime().ToString("o"),
        ["coverArt"] = p.cover ?? "",
    };

    private static XElement SummaryXml(XNamespace ns, Dictionary<string, object> s)
    {
        var el = new XElement(ns + "playlist");
        foreach (var (k, v) in s)
            el.SetAttributeValue(k, v is bool b ? (b ? "true" : "false") : v.ToString());
        return el;
    }

    [HttpGet, HttpPost]
    [Route("rest/getPlaylists")]
    [Route("rest/getPlaylists.view")]
    public async Task<IActionResult> GetPlaylists()
    {
        var parameters = await _parser.ExtractAllParametersAsync(Request);
        var format = parameters.GetValueOrDefault("f", "xml");
        var owner = parameters.GetValueOrDefault("u", "");
        (byte[] Body, string? ContentType) result;
        try
        {
            result = await _proxy.RelayAsync("rest/getPlaylists", parameters);
        }
        catch (HttpRequestException ex)
        {
            return _builder.CreateError(format, 0, $"Error connecting to Subsonic server: {ex.Message}");
        }

        var extra = LoadAll();
        if (extra.Count == 0) return File(result.Body, result.ContentType ?? $"application/{format}");

        try
        {
            if (format == "json")
            {
                var root = JsonNode.Parse(result.Body)!;
                var resp = root["subsonic-response"]!;
                if ((string?)resp["status"] != "ok") return File(result.Body, result.ContentType ?? "application/json");
                var playlists = resp["playlists"] as JsonObject ?? new JsonObject();
                resp["playlists"] = playlists;
                var arr = playlists["playlist"] as JsonArray ?? new JsonArray();
                playlists["playlist"] = arr;
                for (var i = 0; i < extra.Count; i++)
                    arr.Insert(i, JsonSerializer.SerializeToNode(Summary(extra[i], owner)));
                return Content(root.ToJsonString(), "application/json; charset=utf-8");
            }

            var doc = XDocument.Parse(System.Text.Encoding.UTF8.GetString(result.Body));
            var ns = doc.Root!.Name.Namespace;
            if ((string?)doc.Root.Attribute("status") != "ok") return File(result.Body, result.ContentType ?? "application/xml");
            var pls = doc.Root.Element(ns + "playlists");
            if (pls == null) { pls = new XElement(ns + "playlists"); doc.Root.Add(pls); }
            pls.AddFirst(extra.Select(p => SummaryXml(ns, Summary(p, owner))));
            return Content(doc.ToString(), "application/xml; charset=utf-8");
        }
        catch (Exception ex)
        {
            _logger.LogWarning(ex, "Could not merge discovery playlists into getPlaylists");
            return File(result.Body, result.ContentType ?? $"application/{format}");
        }
    }

    [HttpGet, HttpPost]
    [Route("rest/getPlaylist")]
    [Route("rest/getPlaylist.view")]
    public async Task<IActionResult> GetPlaylist()
    {
        var parameters = await _parser.ExtractAllParametersAsync(Request);
        var format = parameters.GetValueOrDefault("f", "xml");
        var id = parameters.GetValueOrDefault("id", "");

        if (!id.StartsWith(Prefix))
        {
            try
            {
                var result = await _proxy.RelayAsync("rest/getPlaylist", parameters);
                return File(result.Body, result.ContentType ?? $"application/{format}");
            }
            catch (HttpRequestException ex)
            {
                return _builder.CreateError(format, 0, $"Error connecting to Subsonic server: {ex.Message}");
            }
        }

        var p = LoadAll().FirstOrDefault(x => x.id == id);
        if (p == null) return _builder.CreateError(format, 70, "Playlist not found");

        var songs = await Task.WhenAll(p.tracks.Select(t => GetSong(t.id)));
        var found = songs.Where(s => s != null).Cast<Song>().ToList();
        var summary = Summary(p, parameters.GetValueOrDefault("u", ""));
        summary["songCount"] = found.Count;
        summary["duration"] = found.Sum(s => s.Duration ?? 0);

        if (format == "json")
        {
            summary["entry"] = found.Select(s => _builder.ConvertSongToJson(s)).ToList();
            return _builder.CreateJsonResponse(new { status = "ok", version = "1.16.1", playlist = summary });
        }

        var ns = XNamespace.Get(SubsonicNamespace);
        var el = SummaryXml(ns, summary);
        foreach (var s in found)
        {
            var entry = _builder.ConvertSongToXml(s, ns);
            entry.Name = ns + "entry";
            el.Add(entry);
        }
        var doc = new XDocument(new XElement(ns + "subsonic-response",
            new XAttribute("status", "ok"), new XAttribute("version", "1.16.1"), el));
        return Content(doc.ToString(), "application/xml; charset=utf-8");
    }

    private async Task<Song?> GetSong(string deezerId)
    {
        if (SongCache.TryGetValue(deezerId, out var hit) && DateTime.UtcNow - hit.At < CacheTtl) return hit.Song;
        await Gate.WaitAsync();
        try
        {
            var song = await _metadata.GetSongAsync("deezer", deezerId);
            if (song != null) SongCache[deezerId] = (song, DateTime.UtcNow);
            return song;
        }
        catch (Exception ex)
        {
            _logger.LogWarning(ex, "Discovery track {Id} unavailable", deezerId);
            return null;
        }
        finally
        {
            Gate.Release();
        }
    }
}
