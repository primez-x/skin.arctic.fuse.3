import json
import os
import random
import re
import shutil
import stat
import tempfile
import time
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, quote_plus, urlsplit

import xbmc
import xbmcaddon
import xbmcvfs


ADDON_ID = "skin.arctic.fuse.3"
RECOVERY_FILE = "update_recovery.version"
INVALID_WINDOW_IDS = {9999, 10101}
RECOVERY_DELAY_SECONDS = 6.0
RECOVERY_SETTLE_SECONDS = 1.5


def _log(message, level=xbmc.LOGINFO):
    xbmc.log(f"{ADDON_ID}:update_recovery: {message}", level=level)


def _addon_version():
    return xbmcaddon.Addon(ADDON_ID).getAddonInfo("version")


def _profile_path():
    path = xbmcvfs.translatePath(f"special://profile/addon_data/{ADDON_ID}/")
    os.makedirs(path, exist_ok=True)
    return path


def _version_file_path():
    return os.path.join(_profile_path(), RECOVERY_FILE)


def _read_recovered_version():
    try:
        with open(_version_file_path(), "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def _write_recovered_version(version):
    with open(_version_file_path(), "w", encoding="utf-8") as handle:
        handle.write(version)


SKINUSERS_FILE = "script-skinvariables-skinusers.xml"
SKINUSERS_TEMPLATE = "special://skin/shortcuts/skinvariables-skinusers.xmltemplate"
GENERATED_STANDIN = "script-skinvariables-generator-includes-.xml"
GENERATED_USER_FILE = "script-skinvariables-generator-includes-{slug}.xml"
SKIN_SETTINGS_FILE = "special://profile/addon_data/skin.arctic.fuse.3/settings.xml"
SKINVARIABLES_NODES = "special://profile/addon_data/script.skinvariables/nodes/skin.arctic.fuse.3/"
LEGACY_EXTRAS_PREFIX = "special://skin/extras"
RESOURCE_EXTRAS_PREFIX = "resource://resource.images.arctic.fuse.3/extras"
IMAGE_EXTENSIONS = {".jpg", ".png"}
MIGRATION_ROLLBACK_SUFFIX = ".before-resource-image-migration"


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeError):
        return None


def _restore_skin_user_includes():
    """Point the skin-user include at the logged-in user's generated includes again.

    Workaround: script.skinvariables writes script-skinvariables-skinusers.xml only when a
    skin user logs in, and an install or update of the skin replaces 1080i/, so a logged-in
    user would get the packaged stand-in (no menus or widgets) until the next login. This
    rewrites it exactly as the login does and, if the user's generated file is missing,
    seeds it with the default stand-ins so the include file exists; script.skinvariables
    hashes that file's content, so it still regenerates it. The durable fix is for
    script.skinvariables to rewrite the skin-user file in update_xml.
    Returns True when a file was written."""
    slug = xbmc.getInfoLabel("Skin.String(SkinVariables.SkinUser)")
    if not slug:
        return False
    template = _read(xbmcvfs.translatePath(SKINUSERS_TEMPLATE))
    if not template:
        return False
    folder = xbmcvfs.translatePath("special://skin/1080i/")
    written = False
    content = template.format(slug=slug)
    target = os.path.join(folder, SKINUSERS_FILE)
    if _read(target) != content:
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(content)
        written = True
    user_file = os.path.join(folder, GENERATED_USER_FILE.format(slug=slug))
    standin = _read(os.path.join(folder, GENERATED_STANDIN))
    if not os.path.exists(user_file) and standin is not None:
        with open(user_file, "w", encoding="utf-8") as handle:
            handle.write(standin)
        written = True
    if written:
        _log(f"Restored the skin user include for {slug}.")
    return written


def _resource_image_path(value):
    if not isinstance(value, str):
        return None
    if value == LEGACY_EXTRAS_PREFIX:
        suffix = ""
    elif value.startswith(LEGACY_EXTRAS_PREFIX + "/"):
        suffix = value[len(LEGACY_EXTRAS_PREFIX) + 1:]
    elif value == f"{RESOURCE_EXTRAS_PREFIX}/backgrounds/pink_blur.jpg":
        suffix = "backgrounds/pink_blur.jpg"
    else:
        return None

    if suffix == "backgrounds/pink_blur.jpg":
        suffix = "backgrounds/blur/pink_blur.jpg"

    target = f"{RESOURCE_EXTRAS_PREFIX}/{suffix}" if suffix else RESOURCE_EXTRAS_PREFIX
    if suffix.endswith("/") or not suffix:
        directory_target = target if target.endswith("/") else target + "/"
        return directory_target if xbmcvfs.exists(directory_target) else None
    extension = os.path.splitext(suffix)[1].lower()
    if extension in IMAGE_EXTENSIONS:
        return target if xbmcvfs.exists(target) else None
    if not extension:
        directory_target = target.rstrip("/") + "/"
        return directory_target if xbmcvfs.exists(directory_target) else None
    return None


def _read_migration_settings():
    """Return the optional settings root and a separate completion status."""
    path = xbmcvfs.translatePath(SKIN_SETTINGS_FILE)
    try:
        with open(path, "r", encoding="utf-8") as source:
            return ET.fromstring(source.read()), True
    except FileNotFoundError:
        return None, True
    except (OSError, UnicodeError, ET.ParseError) as error:
        _log(f"Could not read skin settings during profile migration: {error}", xbmc.LOGWARNING)
        return None, False


def _migrate_skin_setting_images():
    root, complete = _read_migration_settings()
    if root is None:
        return False, complete

    changed = False
    for setting in root.iter("setting"):
        setting_id = setting.get("id", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", setting_id):
            continue
        current = setting.get("value")
        if current is None:
            current = setting.text or ""
        replacement = _resource_image_path(current)
        if replacement is None:
            continue
        if xbmc.getInfoLabel(f"Skin.String({setting_id})") != current:
            continue
        xbmc.executebuiltin(f"Skin.SetString({setting_id},{replacement})")
        changed = True
    return changed, True


def _rewrite_saved_values(value, rewrite_value, rewrite_record=None):
    if isinstance(value, dict):
        changed = False
        rewritten = {}
        for key, child in value.items():
            rewritten_child, child_changed = _rewrite_saved_values(child, rewrite_value, rewrite_record)
            if rewritten_child is not _REMOVED:
                rewritten[key] = rewritten_child
            changed = changed or child_changed
        if rewrite_record:
            rewritten, record_changed = rewrite_record(value, rewritten)
            changed = changed or record_changed
        return rewritten, changed
    if isinstance(value, list):
        changed = False
        rewritten = []
        for child in value:
            rewritten_child, child_changed = _rewrite_saved_values(child, rewrite_value, rewrite_record)
            if rewritten_child is not _REMOVED:
                rewritten.append(rewritten_child)
            changed = changed or child_changed
        return rewritten, changed
    replacement = rewrite_value(value)
    if replacement is None:
        return value, False
    return replacement, True


def _write_json_atomically(path, value):
    folder = os.path.dirname(path)
    filename = os.path.basename(path)
    handle, temporary_path = tempfile.mkstemp(prefix=f".{filename}.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=False, indent=4)
            output.write("\n")
        os.replace(temporary_path, path)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _migrate_saved_shortcut_values(rewrite_value, rollback_suffix, rewrite_record=None, pending_plex_only=False):
    """Return (changed, complete) while preserving successful sibling migrations."""
    folder = xbmcvfs.translatePath(SKINVARIABLES_NODES)
    try:
        filenames = sorted(os.listdir(folder))
    except FileNotFoundError:
        return False, True
    except OSError as error:
        _log(f"Could not read saved shortcut folder: {error}", xbmc.LOGWARNING)
        return False, False

    changed = False
    complete = True
    for filename in filenames:
        if not filename.endswith(".json"):
            continue
        path = os.path.join(folder, filename)
        try:
            if not stat.S_ISREG(os.stat(path).st_mode):
                continue
            with open(path, "r", encoding="utf-8") as source:
                saved = json.load(source)
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            _log(f"Could not read saved shortcut data {filename}: {error}", xbmc.LOGWARNING)
            complete = False
            continue

        if pending_plex_only and _rewrite_saved_values(saved, _plex_only_value, _plex_only_record)[1]:
            # A failed save must not send a retired list through an older mapping.
            complete = False
            continue
        rewritten, file_changed = _rewrite_saved_values(saved, rewrite_value, rewrite_record)
        if rewritten is _REMOVED:
            rewritten = []
        if not file_changed:
            continue

        rollback = path + rollback_suffix
        try:
            if not os.path.exists(rollback):
                shutil.copy2(path, rollback)
            _write_json_atomically(path, rewritten)
        except OSError as error:
            _log(f"Could not migrate saved shortcut data {filename}: {error}", xbmc.LOGWARNING)
            complete = False
            continue
        changed = True
    return changed, complete


def _migrate_saved_shortcut_images():
    return _migrate_saved_shortcut_values(_resource_image_path, MIGRATION_ROLLBACK_SUFFIX)


def _migrate_legacy_image_paths():
    settings_changed, settings_complete = _migrate_skin_setting_images()
    shortcut_data_changed, shortcuts_complete = _migrate_saved_shortcut_images()
    if settings_changed or shortcut_data_changed:
        _log("Migrated legacy skin image paths to the resource add-on.")
    return settings_changed or shortcut_data_changed, settings_complete and shortcuts_complete


PLEX_LISTS_PATH = "plugin://plugin.video.plexkodiconnect/?mode=discover_lists"
PLEX_TRENDING_PATH = "plugin://plugin.video.plexkodiconnect/?mode=discover_hub&hub_id=trending-for-you"
TRAKT_LIST_ROUTES = {
    "trakt_searchlists", "trakt_trendinglists", "trakt_popularlists", "trakt_likedlists",
    "trakt_mylists", "trakt_inlists", "trakt_userslists", "trakt_userlist",
    "random_trendinglists", "random_popularlists", "random_likedlists", "random_mylists",
}
SHORTCUT_ACTION = re.compile(
    r"((?:ActivateWindow\([^,()]+,)|(?:RunPlugin\())(.+?)(,return\)|\))", re.IGNORECASE)


def _plex_source_path(value):
    if not isinstance(value, str):
        return None
    if value in {"DefaultSearch-TMDBListsTrakt", "DefaultSearch-PlexLists"}:
        return PLEX_LISTS_PATH
    if len(value) > 1 and value[0] in {'"', "'"} and value[-1] == value[0]:
        path = _plex_source_path(value[1:-1])
        return value[0] + path + value[-1] if path else None
    action = SHORTCUT_ACTION.fullmatch(value)
    if action:
        path = _plex_source_path(action[2])
        return action[1] + path + action[3] if path else None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme != "plugin" or parsed.netloc != "plugin.video.themoviedb.helper" or parsed.path not in {"", "/"}:
        return None
    info = parse_qs(parsed.query).get("info", [])
    if len(info) != 1:
        return None
    if info[0] in TRAKT_LIST_ROUTES:
        return PLEX_LISTS_PATH
    if info[0] in {"trakt_becauseyouwatched", "trakt_becausemostwatched"}:
        return PLEX_TRENDING_PATH
    return None


def _plex_source_label(path):
    action = SHORTCUT_ACTION.fullmatch(path)
    if action:
        return _plex_source_label(action[2])
    if len(path) > 1 and path[0] in {'"', "'"} and path[-1] == path[0]:
        return _plex_source_label(path[1:-1])
    return "Plex: Trending for You" if path == PLEX_TRENDING_PATH else "My Plex Lists"


def _rewrite_plex_shortcut_record(original, rewritten):
    changed = False
    for key in ("path", "widget_path"):
        replacement = _plex_source_path(original.get(key))
        if replacement is None:
            continue
        for label_key in ("label", "name", "widget_label"):
            if label_key in original:
                rewritten[label_key] = _plex_source_label(replacement)
                changed = True
    return rewritten, changed


def _migrate_plex_skin_settings(pending_plex_only=False):
    root, complete = _read_migration_settings()
    if root is None:
        return False, complete
    settings = {node.get("id", "").lower(): node for node in root.iter("setting")}
    changed = False
    for normalized_id, node in settings.items():
        if node.get("type", "string") != "string":
            continue
        setting_id = node.get("id")
        if not setting_id or not re.fullmatch(r"[A-Za-z0-9_.-]+", setting_id):
            continue
        current = xbmc.getInfoLabel(f"Skin.String({setting_id})")
        if pending_plex_only and _plex_only_value(current) is not None:
            continue
        replacement = None
        if re.fullmatch(r"customrating\.(movies|tvshows)\.item0[123]", normalized_id) and current == "Trakt":
            replacement = "Plex"
        elif normalized_id == "homeswitcher.1106.upnextmode" and current == "trakt_calendar":
            replacement = "library_nextaired"
        else:
            replacement = _plex_source_path(current)
        if replacement is None:
            continue
        xbmc.executebuiltin(f"Skin.SetString({setting_id},{replacement})")
        if normalized_id.endswith(".path"):
            label = settings.get(normalized_id[:-5] + ".label")
            if label is not None and label.get("type", "string") == "string":
                label_id = label.get("id")
                xbmc.executebuiltin(f"Skin.SetString({label_id},{_plex_source_label(replacement)})")
        changed = True
    if xbmc.getInfoLabel("Skin.String(Migration.PlexBadges)") != "1":
        badge_changed = False
        for suffix in ("Watchlist", "Favourites"):
            old, new = f"Indicator.Trakt{suffix}", f"Indicator.Plex{suffix}"
            saved = settings.get(old.lower())
            if saved is None:
                continue
            enabled = saved.get("value", saved.text or "") == "true"
            # Skin conditions create new false settings before the first migration.
            xbmc.executebuiltin(f"Skin.SetBool({new})" if enabled else f"Skin.Reset({new})")
            xbmc.executebuiltin(f"Skin.Reset({old})")
            badge_changed = True
        if badge_changed:
            xbmc.executebuiltin("Skin.SetString(Migration.PlexBadges,1)")
            changed = True
    return changed, True


def _migrate_plex_sources(pending_plex_only=False):
    settings_changed, settings_complete = _migrate_plex_skin_settings(pending_plex_only)
    shortcuts_changed, shortcuts_complete = _migrate_saved_shortcut_values(
        _plex_source_path, ".before-plex-source-migration", _rewrite_plex_shortcut_record, pending_plex_only)
    if shortcuts_changed:
        xbmc.executebuiltin("ClearProperty(Shortcuts.Checked.Version,Home)")
    if settings_changed or shortcuts_changed:
        _log("Migrated legacy Trakt sources to Plex.")
    return settings_changed or shortcuts_changed, settings_complete and shortcuts_complete


PLEX_DISCOVER_MARKER = "Migration.PlexDiscover"
PLEX_DISCOVER_SEARCHES = {
    "DefaultSearch-TMDBMovies": ("DefaultSearch-PlexMovies", "Movies (Plex)"),
    "DefaultSearch-TMDBShows": ("DefaultSearch-PlexShows", "TV Shows (Plex)"),
}
# TMDb Helper list (info=) -> Plex Discover hub and its Plex title
PLEX_DISCOVER_HUBS = {
    "popular": ("trending-plex", "Trending on Plex"),
    "top_rated": ("recommended-on-services", "Recommended on Your Services"),
    "upcoming": ("coming-soon", "Coming Soon"),
    "trending_day": ("top_watchlisted", "Most Watchlisted This Week"),
    "trending_week": ("top_watchlisted", "Most Watchlisted This Week"),
    "now_playing": ("new-for-you", "New on Your Services"),
    "genres": ("genres", "Browse by Genre"),
}


def _rewrite_plex_discover_record(original, rewritten):
    path = original.get("path")
    if not isinstance(path, str):
        return rewritten, False
    if path in PLEX_DISCOVER_SEARCHES:
        rewritten["path"], rewritten["label"] = PLEX_DISCOVER_SEARCHES[path]
        return rewritten, True
    if not path.startswith("plugin://plugin.video.themoviedb.helper/?"):
        return rewritten, False
    info = parse_qs(path.partition("?")[2]).get("info", [""])[0]
    if info not in PLEX_DISCOVER_HUBS:
        return rewritten, False
    hub_id, rewritten["label"] = PLEX_DISCOVER_HUBS[info]
    rewritten["path"] = f"plugin://plugin.video.plexkodiconnect/?mode=discover_hub&hub_id={hub_id}"
    rewritten["icon"] = f"{RESOURCE_EXTRAS_PREFIX}/icons/plex.png"
    return rewritten, True


def _request_menu_build():
    # A new build time, as the menu editor sets, makes script.skinvariables build the menus
    # again: the update check of that add-on does not look at the saved menus
    xbmc.executebuiltin(f"Skin.SetString(Shortcuts.RebuildDateTime,{time.strftime('%Y-%m-%d_%H:%M:%S')})")


def _migrate_plex_discover():
    """Change the TMDb search and discover rows of the saved menus to Plex Discover, once.

    The marker keeps a TMDb row the user adds later. Returns True when a menu changed."""
    if xbmc.getInfoLabel(f"Skin.String({PLEX_DISCOVER_MARKER})") == "1":
        return False
    changed, complete = _migrate_saved_shortcut_values(
        lambda value: None, ".before-plex-discover-migration", _rewrite_plex_discover_record)
    if complete:
        xbmc.executebuiltin(f"Skin.SetString({PLEX_DISCOVER_MARKER},1)")
    if changed:
        # script.skinvariables saves menu edits from these cached copies of the files
        for filename in os.listdir(xbmcvfs.translatePath(SKINVARIABLES_NODES)):
            if filename.endswith(".json"):
                xbmc.executebuiltin(f"ClearProperty(SkinVariables.ShortcutsNode.{ADDON_ID}-{filename},Home)")
        _request_menu_build()
        _log("Changed the saved TMDb search and discover rows to Plex Discover.")
    return changed


PLEX_ONLY_MARKER = "Migration.PlexOnly"
_REMOVED = object()


def _plex_only_value(value):
    if not isinstance(value, str):
        return None
    searches = {"DefaultSearch-TMDBPeople": "DefaultSearch-PlexPeople",
                "DefaultSearch-TMDBSets": "DefaultSearch-PlexSets",
                **{key: row[0] for key, row in PLEX_DISCOVER_SEARCHES.items()}}
    if value in searches:
        return searches[value]
    if value.startswith("DefaultSearch-TMDB"):
        return _REMOVED
    if not re.search(r"themoviedb\.helper|tmdbhelper", value, re.I):
        return None
    if len(value) > 1 and value[0] in {'"', "'"} and value[0] == value[-1]:
        path = _plex_only_value(value[1:-1])
        return value[0] + path + value[-1] if isinstance(path, str) else _REMOVED
    action = SHORTCUT_ACTION.fullmatch(value)
    if action:
        path = _plex_only_value(action[2])
        if isinstance(path, str) and re.fullmatch(r"ActivateWindow\([a-z0-9]+,", action[1], re.I):
            return action[1] + path + action[3]
        return _REMOVED
    try:
        url = urlsplit(value)
    except ValueError:
        return _REMOVED
    if url.scheme == "plugin" and url.netloc == "plugin.video.themoviedb.helper":
        args = parse_qs(url.query)
        if any(len(values) != 1 for values in args.values()):
            return _REMOVED
        info = args.get("info", [""])[0]
        if info == "genres" and not (set(args) - {"info", "widget", "reload", "nextpage"}):
            return "plugin://plugin.video.plexkodiconnect/?mode=discover_hub&hub_id=genres"
        if (info == "search" and len(args.get("query", [])) == 1
                and not (set(args) - {"info", "tmdb_type", "query", "widget", "reload", "nextpage"})):
            kind = args.get("tmdb_type", [""])[0]
            query = quote_plus(args["query"][0])
            if kind == "collection":
                return "plugin://plugin.video.plexkodiconnect/?mode=browseplex&key=/hubs/search&plex_type=collection&query=" + query
            if kind == "person":
                return "plugin://plugin.video.plexkodiconnect/starlight/people?native=1&query=" + query
            if kind in ("movie", "tv"):
                target = "movie" if kind == "movie" else "show"
                return f"plugin://plugin.video.plexkodiconnect/?mode=discover_search&plex_type={target}&text={query}"
    return _REMOVED


def _plex_only_record(original, rewritten):
    if any(original.get(key) and key not in rewritten for key in ("path", "widget_path", "action")):
        return _REMOVED, True
    if original.get("path") != rewritten.get("path"):
        for name in ("label", "name"):
            if name in rewritten and isinstance(rewritten[name], str):
                rewritten[name] = rewritten[name].replace("TMDb", "Plex")
        return rewritten, True
    return rewritten, False


def _migrate_plex_only():
    if xbmc.getInfoLabel(f"Skin.String({PLEX_ONLY_MARKER})") == "1":
        return False
    changed, complete = _migrate_saved_shortcut_values(
        _plex_only_value, ".before-plex-only", _plex_only_record)
    if changed:
        for name in os.listdir(xbmcvfs.translatePath(SKINVARIABLES_NODES)):
            if name.endswith(".json"):
                xbmc.executebuiltin(f"ClearProperty(SkinVariables.ShortcutsNode.{ADDON_ID}-{name},Home)")
        _request_menu_build()
    settings, read_ok = _read_migration_settings()
    if settings is not None:
        # Rating sources in use, for movies and for shows
        ratings = {}
        for node in settings.iter("setting"):
            slot = node.get("id", "").lower().rpartition(".")
            if slot[0].startswith("customrating."):
                ratings.setdefault(slot[0], set()).add(node.get("value", node.text or "").lower())
        backup = xbmcvfs.translatePath(SKIN_SETTINGS_FILE) + ".before-plex-only"
        transfers = {name.lower(): name for name in (
            "EnableBlur", "EnableCrop", "DisableRatings", "Blur.Size", "Blur.Radius")}
        for node in settings.iter("setting"):
            name = node.get("id", "")
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
                continue
            value = node.get("value", node.text or "")
            retired_rating = name.lower().startswith("customrating.") and value.lower() in (
                "tmdb", "mdblist", "letterboxd", "metacritic", "awards")
            replacement = _plex_only_value(value)
            legacy = name.lower().startswith("tmdbhelper.")
            if not (legacy or retired_rating or replacement):
                continue
            if not os.path.exists(backup):
                try:
                    shutil.copy2(xbmcvfs.translatePath(SKIN_SETTINGS_FILE), backup)
                except OSError as error:
                    _log(f"Could not back up skin settings: {error}", xbmc.LOGWARNING)
                    return None
            if legacy:
                target = transfers.get(name.partition(".")[2].lower())
                if target in ("Blur.Size", "Blur.Radius"):
                    if re.fullmatch(r"[0-9]{1,4}", value):
                        xbmc.executebuiltin(f"Skin.SetString(PlexHelper.{target},{value})")
                elif target:
                    action = "SetBool" if value.lower() == "true" else "Reset"
                    xbmc.executebuiltin(f"Skin.{action}(PlexHelper.{target})")
                xbmc.executebuiltin(f"Skin.Reset({name})")
                changed = True
            elif retired_rating:
                used = ratings[name.lower().rpartition(".")[0]]
                source = next(s for s in ("RottenTomatoesCritic", "IMDb", "RottenTomatoesUser", "Plex") if s.lower() not in used)
                used.add(source.lower())
                xbmc.executebuiltin(f"Skin.SetString({name},{source})")
                changed = True
            else:
                if replacement is _REMOVED:
                    xbmc.executebuiltin(f"Skin.Reset({name})")
                    changed = True
                elif replacement:
                    xbmc.executebuiltin(f"Skin.SetString({name},{replacement})")
                    changed = True
    if not complete or not read_ok:
        return None
    xbmc.executebuiltin(f"Skin.SetString({PLEX_ONLY_MARKER},1)")
    return changed


SEARCH_TABS_MARKER = "Migration.SearchTabs"
# Search tab -> label of the skin before 4.13.0 and label now. The first four lead the tabs.
SEARCH_TAB_LABELS = {
    "DefaultSearch-PlexMovies": ("Movies (Plex)", "Movies"),
    "DefaultSearch-PlexShows": ("TV Shows (Plex)", "TV Shows"),
    "DefaultSearch-Movies": ("Movies", "My Movies"),
    "DefaultSearch-TvShows": ("TV Shows", "My TV Shows"),
    "DefaultSearch-Albums": ("Albums", "My Albums"),
    "DefaultSearch-Artists": ("Artists", "My Artists"),
    "DefaultSearch-YTM4KSongs": ("YTM4K Songs", "Songs"),
    "DefaultSearch-YTM4KArtists": ("YTM4K Artists", "Artists"),
    "DefaultSearch-YTM4KAlbums": ("YTM4K Albums", "Albums"),
    "DefaultSearch-YTM4KPlaylists": ("YTM4K Playlists", "Playlists"),
}
SEARCH_TABS_FIRST = tuple(SEARCH_TAB_LABELS)[:4]


def _migrate_search_tabs():
    """Give the saved Search tabs the order and the short labels of the skin default, once.

    A label the user changed stays. Returns True when the menu changed."""
    if xbmc.getInfoLabel(f"Skin.String({SEARCH_TABS_MARKER})") == "1":
        return False

    def rewrite(menu):
        tabs = []
        for tab in menu:
            old, new = SEARCH_TAB_LABELS.get(tab.get("path"), (None, None)) if isinstance(tab, dict) else (None, None)
            tabs.append(dict(tab, label=new) if old and tab.get("label") == old else tab)
        tabs.sort(key=lambda tab: SEARCH_TABS_FIRST.index(tab["path"]) if isinstance(tab, dict)
                  and tab.get("path") in SEARCH_TABS_FIRST else len(SEARCH_TABS_FIRST))
        return tabs, tabs != menu

    changed, complete = _migrate_menu(
        xbmcvfs.translatePath(SKINVARIABLES_NODES), YOUTUBE_SEARCH_MENU, rewrite, ".before-search-tabs-migration")
    if complete:
        xbmc.executebuiltin(f"Skin.SetString({SEARCH_TABS_MARKER},1)")
    if changed:
        _request_menu_build()
        _log("Sorted and renamed the saved Search tabs.")
    return changed


DISCOVER_SUBMENU_MARKER = "Migration.DiscoverShortcuts"


def _migrate_discover_submenu():
    """Move the Discover submenu shortcuts, such as Watchlist, to the Home submenu, once.

    The search icon has no submenu. Version 4.15.0 made rows of the shortcuts on the Discover
    page; these rows go. Returns True when a menu changed."""
    if xbmc.getInfoLabel(f"Skin.String({DISCOVER_SUBMENU_MARKER})") == "1":
        return False
    folder = xbmcvfs.translatePath(SKINVARIABLES_NODES)
    try:
        with open(os.path.join(folder, "skinvariables-shortcut-1104submenu.json"), "r", encoding="utf-8") as source:
            shortcuts = [item for item in json.load(source) if item.get("path")]
    except FileNotFoundError:
        shortcuts = []
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        _log(f"Could not read the saved Discover submenu: {error}", xbmc.LOGWARNING)
        return False
    moved = {item["path"] for item in shortcuts}

    def add(menu):
        paths, used = {item.get("path") for item in menu}, _saved_guids(menu)
        # Kodi writes "plugin://id/?" for an open "plugin://id?" folder. Without the slash, Back
        # does not see that the user is at the start folder, and shows the add-on's first page.
        new = [dict(item, path=re.sub(r"^(plugin://[^/?]+)\?", r"\1/?", item["path"]), guid=_new_guid(used))
               for item in shortcuts]
        new = [item for item in new if item["path"] not in paths]
        return menu + new, bool(new)

    def remove(menu):
        rows = [row for row in menu if row.get("path") not in moved]
        return rows, rows != menu

    suffix = ".before-discover-shortcuts-migration"
    added, complete = _migrate_menu(folder, "skinvariables-shortcut-homesubmenu.json", add, suffix)
    if not complete:
        return False
    removed, complete = _migrate_menu(folder, "skinvariables-shortcut-1104widgets.json", remove, suffix)
    if complete:
        xbmc.executebuiltin(f"Skin.SetString({DISCOVER_SUBMENU_MARKER},1)")
    if added or removed:
        _request_menu_build()
        _log("Moved the Discover submenu shortcuts to the Home submenu.")
    return added or removed


DOWNLOADS_MARKER = "Migration.DownloadsRow"
DOWNLOADS_ROW = {
    "label": "Downloading",
    "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/download.png",
    "path": "Downloads",
    "target": "videos",
    "widget_style": "Landscape",
}


def _add_downloads_row():
    """Add the Downloads row below the first row of a saved Home menu, once.

    The marker keeps a row the user removes later removed. Returns True when the menu changed."""
    if xbmc.getInfoLabel(f"Skin.String({DOWNLOADS_MARKER})") == "1":
        return False

    def add(menu):
        if any(row.get("path") == DOWNLOADS_ROW["path"] for row in menu):
            return menu, False
        return menu[:1] + [dict(DOWNLOADS_ROW, guid=_new_guid(_saved_guids(menu)))] + menu[1:], True

    changed, complete = _migrate_menu(
        xbmcvfs.translatePath(SKINVARIABLES_NODES), "skinvariables-shortcut-homewidgets.json", add,
        ".before-downloads-row-migration")
    if complete:
        xbmc.executebuiltin(f"Skin.SetString({DOWNLOADS_MARKER},1)")
    if changed:
        _request_menu_build()
        _log("Added the Downloads row to the saved Home menu.")
    return changed


SMARTTUBE_ID = "plugin.video.smarttube"
YOUTUBE_SEARCH_MARKER = "Migration.YouTubeSearch"
YOUTUBE_SEARCH_MENU = "skinvariables-shortcut-searchwidgets.json"
YOUTUBE_SEARCH_ENTRY = {
    "label": "YouTube",
    "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/youtube.png",
    "path": "DefaultSearch-Youtube",
    "target": "videos",
    "widget_style": "Landscape",
}


def _saved_guids(value):
    if isinstance(value, dict):
        guids = {value["guid"]} if isinstance(value.get("guid"), str) else set()
        for child in value.values():
            guids |= _saved_guids(child)
        return guids
    if isinstance(value, list):
        return set().union(*map(_saved_guids, value))
    return set()


def _new_guid(used):
    # The format script.skinvariables gives new menu items
    while True:
        guid = f"guid-{random.randrange(16**8):08x}"
        if guid not in used:
            return guid


def _add_youtube_search_widget():
    """Add the YouTube search widget to a user search menu saved before the skin default had the widget.

    Runs on every start until done, because SmartTube can be installed after the skin update.
    The marker keeps a widget the user removes later removed. Returns True when the menu changed."""
    if xbmc.getInfoLabel(f"Skin.String({YOUTUBE_SEARCH_MARKER})") == "1":
        return False
    if not xbmc.getCondVisibility(f"System.HasAddon({SMARTTUBE_ID})"):
        return False
    path = os.path.join(xbmcvfs.translatePath(SKINVARIABLES_NODES), YOUTUBE_SEARCH_MENU)
    try:
        with open(path, "r", encoding="utf-8") as source:
            menu = json.load(source)
    except FileNotFoundError:
        # script.skinvariables copies the skin default, which has the widget, on first use
        menu = None
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        _log(f"Could not read the saved search menu: {error}", xbmc.LOGWARNING)
        return False
    if menu is not None and not isinstance(menu, list):
        _log("Could not read the saved search menu: not a list of items.", xbmc.LOGWARNING)
        return False

    changed = False
    if menu is not None and not any(
            isinstance(item, dict) and item.get("path") == YOUTUBE_SEARCH_ENTRY["path"] for item in menu):
        menu.append(dict(YOUTUBE_SEARCH_ENTRY, guid=_new_guid(_saved_guids(menu))))
        rollback = path + ".before-youtube-search-migration"
        try:
            if not os.path.exists(rollback):
                shutil.copy2(path, rollback)
            _write_json_atomically(path, menu)
        except OSError as error:
            _log(f"Could not add the YouTube search widget: {error}", xbmc.LOGWARNING)
            return False
        changed = True
    xbmc.executebuiltin(f"Skin.SetString({YOUTUBE_SEARCH_MARKER},1)")
    if changed:
        # script.skinvariables saves menu edits from this cached copy of the file
        xbmc.executebuiltin(f"ClearProperty(SkinVariables.ShortcutsNode.{ADDON_ID}-{YOUTUBE_SEARCH_MENU},Home)")
        xbmc.executebuiltin("ClearProperty(Shortcuts.Checked.Version,Home)")
        _log("Added the YouTube search widget to the saved search menu.")
    return changed


YTM4K_ID = "plugin.audio.ytm4k"
SPOTIFY_PREFIX = "plugin://plugin.audio.spotifykodiconnect/"
YTM4K_MUSIC_MARKER = "Migration.YTM4KMusic"
YTM4K_ROLLBACK_SUFFIX = ".before-ytm4k-music-migration"
YTM4K_SUBMENU_MENU = "skinvariables-shortcut-1103submenu.json"
YTM4K_WIDGETS_MENU = "skinvariables-shortcut-1103widgets.json"
YTM4K_HOME_WIDGETS_MENU = "skinvariables-shortcut-homewidgets.json"

YTM4K_SEARCH_MAP = {
    "DefaultSearch-SpotifySongs": {
        "label": "YTM4K Songs",
        "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/song.png",
        "path": "DefaultSearch-YTM4KSongs",
        "target": "music",
        "widget_style": "Square",
    },
    "DefaultSearch-SpotifyArtists": {
        "label": "YTM4K Artists",
        "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/artist.png",
        "path": "DefaultSearch-YTM4KArtists",
        "target": "music",
        "widget_style": "Square",
    },
    "DefaultSearch-SpotifyAlbums": {
        "label": "YTM4K Albums",
        "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/songs.png",
        "path": "DefaultSearch-YTM4KAlbums",
        "target": "music",
        "widget_style": "Square",
    },
    "DefaultSearch-SpotifyPlaylists": {
        "label": "YTM4K Playlists",
        "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/playlist.png",
        "path": "DefaultSearch-YTM4KPlaylists",
        "target": "music",
        "widget_style": "Square",
    },
}

YTM4K_DEFAULT_SEARCH_ENTRIES = [
    YTM4K_SEARCH_MAP["DefaultSearch-SpotifySongs"],
    YTM4K_SEARCH_MAP["DefaultSearch-SpotifyArtists"],
    YTM4K_SEARCH_MAP["DefaultSearch-SpotifyAlbums"],
    YTM4K_SEARCH_MAP["DefaultSearch-SpotifyPlaylists"],
]

YTM4K_SUBMENU_EXTRAS = [
    {
        "label": "History",
        "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/clock-rotate-left.png",
        "path": "plugin://plugin.audio.ytm4k/history/",
        "target": "music",
    },
    {
        "label": "Cast & Remote",
        "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/tower-broadcast.png",
        "path": "plugin://plugin.audio.ytm4k/cast/",
        "target": "music",
    },
]


def _is_spotify_path(path):
    return isinstance(path, str) and path.startswith(SPOTIFY_PREFIX)


def _ytm4k_submenu_target(path):
    query = parse_qs(urlsplit(path).query)
    action = (query.get("action") or [""])[0]
    mapping = {
        "browse_saved_tracks": ("Liked Songs", "plugin://plugin.audio.ytm4k/liked/", "heart.png"),
        "browse_playlists": ("Playlists", "plugin://plugin.audio.ytm4k/playlists/", "playlist.png"),
        "browse_saved_artists": ("Artists", "plugin://plugin.audio.ytm4k/artists/", "artist.png"),
        "browse_saved_albums": ("Albums", "plugin://plugin.audio.ytm4k/albums/", "cd.png"),
        "search": ("Search", "plugin://plugin.audio.ytm4k/search/", "search.png"),
    }
    label, target_path, icon_name = mapping.get(
        action, ("Quick Picks", "plugin://plugin.audio.ytm4k/quick_picks/", "music.png"))
    return {
        "label": label,
        "path": target_path,
        "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/{icon_name}",
        "target": "music",
    }


def _ytm4k_widget_target(path, label):
    query = parse_qs(urlsplit(path).query)
    action = (query.get("action") or [""])[0]
    filt = (query.get("applyfilter") or [""])[0]
    lower_label = (label or "").strip().lower()
    if filt == "0JQ5DAt0tbjZptfcdMSKl3" or lower_label == "made for you":
        spec = ("Quick Picks", "plugin://plugin.audio.ytm4k/quick_picks/", "music.png")
    elif filt == "0JQ5DAqbMKFGaKcChsSgUO" or lower_label == "new releases":
        spec = ("New Releases", "plugin://plugin.audio.ytm4k/new_releases/", "cd.png")
    elif filt == "0JQ5DAqbMKFQIL0AXnG5AK" or lower_label == "trending":
        spec = ("Charts & Trending", "plugin://plugin.audio.ytm4k/charts/", "arrow-trend-up.png")
    elif filt == "0JQ5DAqbMKFzHmL4tf05da" or lower_label == "mood":
        spec = ("Moods & Genres", "plugin://plugin.audio.ytm4k/moods/", "masks-theater.png")
    elif filt == "0JQ5DAqbMKFAXlCG6QvYQ4" or lower_label == "workout":
        spec = ("Listen Again", "plugin://plugin.audio.ytm4k/listen_again/", "clock-rotate-left.png")
    elif action == "browse_playlists" or lower_label == "featured playlists":
        spec = ("Playlists", "plugin://plugin.audio.ytm4k/playlists/", "playlist.png")
    else:
        spec = ("Quick Picks", "plugin://plugin.audio.ytm4k/quick_picks/", "music.png")
    new_label, target_path, icon_name = spec
    return {
        "label": new_label,
        "path": target_path,
        "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/{icon_name}",
        "target": "music",
    }


def _rewrite_ytm4k_submenu(menu):
    changed = False
    had_spotify = False
    existing_paths = {item.get("path") for item in menu if isinstance(item, dict)}
    rewritten = []
    seen_targets = set()
    for item in menu:
        if not isinstance(item, dict) or not _is_spotify_path(item.get("path")):
            rewritten.append(item)
            continue
        had_spotify = True
        mapped = _ytm4k_submenu_target(item.get("path"))
        target_path = mapped["path"]
        if target_path in existing_paths or target_path in seen_targets:
            changed = True
            continue
        seen_targets.add(target_path)
        updated = dict(item)
        updated.update(mapped)
        rewritten.append(updated)
        changed = True
    if had_spotify:
        used_guids = _saved_guids(rewritten)
        current_paths = {item.get("path") for item in rewritten if isinstance(item, dict)}
        for extra in YTM4K_SUBMENU_EXTRAS:
            if extra["path"] in current_paths:
                continue
            guid = _new_guid(used_guids)
            used_guids.add(guid)
            entry = dict(extra, guid=guid)
            if extra["path"] == "plugin://plugin.audio.ytm4k/history/":
                search_idx = next(
                    (idx for idx, row in enumerate(rewritten)
                     if isinstance(row, dict) and row.get("path") == "plugin://plugin.audio.ytm4k/search/"),
                    len(rewritten),
                )
                rewritten.insert(search_idx, entry)
            else:
                rewritten.append(entry)
            current_paths.add(extra["path"])
            changed = True
    return rewritten, changed


def _rewrite_ytm4k_widgets(menu, home_mode=False):
    changed = False
    existing_paths = {item.get("path") for item in menu if isinstance(item, dict)}
    rewritten = []
    seen_targets = set()
    for item in menu:
        if not isinstance(item, dict) or not _is_spotify_path(item.get("path")):
            rewritten.append(item)
            continue
        if home_mode:
            mapped = {
                "label": "Quick Picks",
                "path": "plugin://plugin.audio.ytm4k/quick_picks/",
                "icon": f"{RESOURCE_EXTRAS_PREFIX}/icons/music.png",
                "target": "music",
            }
        else:
            mapped = _ytm4k_widget_target(item.get("path"), item.get("label"))
        target_path = mapped["path"]
        if target_path in existing_paths or target_path in seen_targets:
            changed = True
            continue
        seen_targets.add(target_path)
        updated = dict(item)
        updated.update(mapped)
        if not updated.get("widget_style"):
            updated["widget_style"] = "Square"
        rewritten.append(updated)
        changed = True
    return rewritten, changed


def _rewrite_ytm4k_search(menu):
    changed = False
    existing_paths = {item.get("path") for item in menu if isinstance(item, dict)}
    rewritten = []
    seen_targets = set()
    for item in menu:
        if not isinstance(item, dict):
            rewritten.append(item)
            continue
        mapped = YTM4K_SEARCH_MAP.get(item.get("path"))
        if mapped is None:
            rewritten.append(item)
            continue
        target_path = mapped["path"]
        if target_path in existing_paths or target_path in seen_targets:
            changed = True
            continue
        seen_targets.add(target_path)
        updated = dict(item)
        updated.update(mapped)
        rewritten.append(updated)
        changed = True
    current_paths = {item.get("path") for item in rewritten if isinstance(item, dict)}
    ytm_paths = {entry["path"] for entry in YTM4K_DEFAULT_SEARCH_ENTRIES}
    if not (current_paths & ytm_paths):
        used_guids = _saved_guids(rewritten)
        for entry in YTM4K_DEFAULT_SEARCH_ENTRIES:
            guid = _new_guid(used_guids)
            used_guids.add(guid)
            rewritten.append(dict(entry, guid=guid))
            changed = True
    return rewritten, changed


def _migrate_menu(folder, filename, rewriter, rollback_suffix):
    path = os.path.join(folder, filename)
    try:
        with open(path, "r", encoding="utf-8") as source:
            menu = json.load(source)
    except FileNotFoundError:
        return False, True
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        _log(f"Could not read {filename}: {error}", xbmc.LOGWARNING)
        return False, False
    if not isinstance(menu, list):
        _log(f"Could not read {filename}: not a list of items.", xbmc.LOGWARNING)
        return False, False
    rewritten, changed = rewriter(menu)
    if not changed:
        return False, True
    rollback = path + rollback_suffix
    try:
        if not os.path.exists(rollback):
            shutil.copy2(path, rollback)
        _write_json_atomically(path, rewritten)
    except OSError as error:
        _log(f"Could not write {filename}: {error}", xbmc.LOGWARNING)
        return False, False
    xbmc.executebuiltin(f"ClearProperty(SkinVariables.ShortcutsNode.{ADDON_ID}-{filename},Home)")
    return True, True


def _migrate_ytm4k_music():
    """Migrate saved Spotify Music Hub, Home music widget, and Search menus to YTM4K once.

    Runs on every start until complete, because plugin.audio.ytm4k can be installed after
    the skin update. The marker preserves later user edits. Returns True when any file or
    setting changed."""
    if xbmc.getInfoLabel(f"Skin.String({YTM4K_MUSIC_MARKER})") == "1":
        return False
    if not xbmc.getCondVisibility(f"System.HasAddon({YTM4K_ID})"):
        return False

    folder = xbmcvfs.translatePath(SKINVARIABLES_NODES)
    jobs = (
        (YTM4K_SUBMENU_MENU, _rewrite_ytm4k_submenu),
        (YTM4K_WIDGETS_MENU, lambda menu: _rewrite_ytm4k_widgets(menu, home_mode=False)),
        (YTM4K_HOME_WIDGETS_MENU, lambda menu: _rewrite_ytm4k_widgets(menu, home_mode=True)),
        (YOUTUBE_SEARCH_MENU, _rewrite_ytm4k_search),
    )
    any_changed = False
    all_complete = True
    for filename, rewriter in jobs:
        changed, complete = _migrate_menu(folder, filename, rewriter, YTM4K_ROLLBACK_SUFFIX)
        any_changed = any_changed or changed
        all_complete = all_complete and complete

    if xbmc.getInfoLabel("Skin.String(HomeSwitcher.1103.Icon)") == f"{RESOURCE_EXTRAS_PREFIX}/icons/spotify.png":
        xbmc.executebuiltin(f"Skin.SetString(HomeSwitcher.1103.Icon,{RESOURCE_EXTRAS_PREFIX}/icons/music.png)")
        any_changed = True

    if all_complete:
        xbmc.executebuiltin(f"Skin.SetString({YTM4K_MUSIC_MARKER},1)")
    if any_changed:
        xbmc.executebuiltin("ClearProperty(Shortcuts.Checked.Version,Home)")
        _log("Migrated Music Hub and Search menus to YTM4K.")
    return any_changed


def _current_window_ids():
    try:
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "method": "GUI.GetProperties",
                "params": {"properties": ["currentwindow"]},
                "id": 1,
            }
        )
        response = json.loads(xbmc.executeJSONRPC(payload))
        window_id = response.get("result", {}).get("currentwindow", {}).get("id", 0)
        return int(window_id or 0), 0
    except (TypeError, ValueError, KeyError):
        return 9999, 0


def _needs_window_recovery():
    window_id, dialog_id = _current_window_ids()
    return window_id in INVALID_WINDOW_IDS or dialog_id in INVALID_WINDOW_IDS


def _is_playing():
    return xbmc.getCondVisibility("Player.HasMedia | Window.IsActive(fullscreenvideo)")


def _run_recovery(monitor):
    _log("Running post-update skin reload recovery.")
    for _ in range(3):
        xbmc.executebuiltin("Dialog.Close(all,true)")
        if monitor.waitForAbort(RECOVERY_SETTLE_SECONDS):
            return
        xbmc.executebuiltin("ActivateWindow(Home)")
        if monitor.waitForAbort(RECOVERY_SETTLE_SECONDS):
            return
        if not _needs_window_recovery():
            return
    _log("Skin reload recovery could not confirm a stable window.", xbmc.LOGWARNING)


def main():
    monitor = xbmc.Monitor()
    version = _addon_version()
    previous_version = _read_recovered_version()

    if xbmc.getSkinDir() != ADDON_ID:
        return

    version_changed = previous_version != version
    plex_only_complete = _migrate_plex_only() is not None
    migrations_complete = plex_only_complete
    if version_changed:
        _, images_complete = _migrate_legacy_image_paths()
        _, plex_complete = _migrate_plex_sources(pending_plex_only=not plex_only_complete)
        migrations_complete = migrations_complete and images_complete and plex_complete
        # Before script.skinvariables regenerates and reloads the skin, so that reload
        # picks the user's includes up (no reload of our own: a version change alone must not
        # reset the GUI, see below)
        _restore_skin_user_includes()
    if plex_only_complete:
        _migrate_plex_discover()
    _add_youtube_search_widget()
    _migrate_ytm4k_music()
    _migrate_search_tabs()
    _migrate_discover_submenu()
    _add_downloads_row()
    if not version_changed and not _needs_window_recovery():
        return

    if monitor.waitForAbort(RECOVERY_DELAY_SECONDS):
        return

    # A version change alone is not a reason to reset the GUI: auto-updates
    # land in the background, often mid-playback or during startup windows.
    # Only recover when the skin reload actually left an invalid window.
    if _needs_window_recovery() and not _is_playing():
        _run_recovery(monitor)
    if migrations_complete:
        _write_recovered_version(version)


if __name__ == "__main__":
    main()
    if xbmc.getSkinDir() == ADDON_ID:
        # Imported here: the module needs xbmcgui, which the startup work does not
        import dialoginfo_details

        # Skin strings live in Kodi's main string table, not in the add-on table
        dialoginfo_details.watch(xbmc.Monitor(), xbmc.getLocalizedString(31997))
