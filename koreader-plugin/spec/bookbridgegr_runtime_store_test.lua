-- Proves sync/status runtime fields and the dashboard cache leave KOReader's
-- global settings file, migrate once after being saved, and keep the existing
-- settings.field API through the attached metatable.

package.path = "koreader-plugin/bookbridgegr.koplugin/?.lua;koreader-plugin/spec/helpers/?.lua;" .. package.path
local runShell = require("run_shell")

local temp_root = os.tmpname()
os.remove(temp_root)
assert(runShell("mkdir -p '" .. temp_root .. "'"))

local function serialize(value)
    if type(value) == "string" then return string.format("%q", value) end
    if type(value) == "number" or type(value) == "boolean" then return tostring(value) end
    if type(value) ~= "table" then return "nil" end
    local parts = {}
    for key, item in pairs(value) do
        parts[#parts + 1] = "[" .. serialize(key) .. "]=" .. serialize(item)
    end
    return "{" .. table.concat(parts, ",") .. "}"
end

package.loaded["datastorage"] = { getSettingsDir = function() return temp_root end }
package.loaded["dump"] = function(value) return serialize(value) end
package.loaded["ffi/util"] = { fsyncOpenedFile = function() end, fsyncDirectory = function() end }
package.loaded["libs/libkoreader-lfs"] = {
    attributes = function(path, attribute)
        local handle = io.open(path, "rb")
        if not handle then return nil end
        handle:close()
        return attribute == "mode" and "file" or { mode = "file" }
    end,
}
package.loaded["luasettings"] = {
    open = function(_, file)
        local data = {}
        local chunk = loadfile(file)
        if chunk then
            local ok, stored = pcall(chunk)
            if ok and type(stored) == "table" then data = stored end
        end
        return {
            file = file,
            data = data,
            readSetting = function(self, key, default)
                if self.data[key] == nil then self.data[key] = default end
                return self.data[key]
            end,
        }
    end,
}

local function assertEqual(actual, expected, label)
    if actual ~= expected then
        error(string.format("%s: expected %s, got %s", label, tostring(expected), tostring(actual)))
    end
end

local Runtime = require("bookbridgegr_runtime")
local state_file = temp_root .. "/bookbridgegr_runtime.lua"
local dashboard_file = temp_root .. "/bookbridgegr_dashboard_cache.lua"

local function load_file(path)
    local chunk = assert(loadfile(path))
    return chunk()
end

-- Legacy global settings hold runtime fields beside a normal preference.
local settings = {
    server_url = "https://books.example/api/v1",
    username = "reader",
    last_sync = { event = "progress_push", at = 100 },
    last_error = { event = "book_sync", code = "timeout", at = 99 },
    last_highlight_sync = { uploaded = 2, at = 95 },
    activity_log = { { kind = "progress_push", text = "Sent reading progress", at = 100 } },
    catalog_dashboard_cache = { savedAt = 50, continueReading = { { id = 1 } } },
}
local runtime, migrated = Runtime.attach(settings)
assert(runtime and migrated, "legacy runtime fields are migrated and reported")
assertEqual(rawget(settings, "last_sync"), nil, "last_sync is removed from global settings")
assertEqual(rawget(settings, "activity_log"), nil, "activity_log is removed from global settings")
assertEqual(rawget(settings, "catalog_dashboard_cache"), nil, "dashboard cache is removed from global settings")
assertEqual(rawget(settings, "server_url"), "https://books.example/api/v1", "preferences stay in global settings")
assertEqual(settings.last_sync.event, "progress_push", "runtime field remains readable through settings")
assertEqual(settings.catalog_dashboard_cache.savedAt, 50, "dashboard cache remains readable through settings")
assertEqual(load_file(state_file).last_error.code, "timeout", "state store was written before removal")
assertEqual(load_file(dashboard_file).catalog_dashboard_cache.continueReading[1].id, 1, "cache store was written")

local same, again = Runtime.attach(settings)
assert(same == runtime and again == false, "attaching an already attached table is a no-op")

-- A normal preference still writes raw into the settings table.
settings.server_url = "https://other.example/api/v1"
assertEqual(rawget(settings, "server_url"), "https://other.example/api/v1", "preferences write normally")
assertEqual(settings.server_url, "https://other.example/api/v1", "preferences read normally")

-- The activity pattern: a store table mutated in place and reassigned to the
-- same field must still mark the state store dirty.
local log = settings.activity_log
table.insert(log, 1, { kind = "book_sync", text = "Synced this book", at = 101 })
settings.activity_log = log
Runtime.flushKey(settings, "activity_log")
assertEqual(load_file(state_file).activity_log[1].kind, "book_sync", "in-place activity edit is persisted")

settings.last_sync = { event = "book_sync", at = 101 }
settings.last_error = nil
Runtime.flushKey(settings, "last_sync")
assertEqual(load_file(state_file).last_sync.at, 101, "new sync state persists")
assertEqual(load_file(state_file).last_error, nil, "cleared error is removed from disk")

-- Catalog's persistSetting routes runtime keys to their store without calling
-- save_settings (which flushes the global file).
local source = assert(io.open("koreader-plugin/bookbridgegr.koplugin/bookbridgegr_catalog.lua", "rb")):read("*a")
local persist_src = assert(source:match("(function bookbridgeGRCatalog:persistSetting.-\nend)"))
local catalog = { settings = settings, global_flushes = 0 }
catalog.save_settings = function() catalog.global_flushes = catalog.global_flushes + 1 end
local env = setmetatable({ bookbridgeGRCatalog = catalog }, { __index = _G })
assert(setfenv(assert(loadstring(persist_src)), env))()
catalog:persistSetting("catalog_dashboard_cache", { savedAt = 60, discover = { { id = 7 } } })
assertEqual(catalog.global_flushes, 0, "dashboard refresh does not flush global settings")
assertEqual(settings.catalog_dashboard_cache.savedAt, 60, "dashboard cache updates in memory")
assertEqual(load_file(dashboard_file).catalog_dashboard_cache.savedAt, 60, "dashboard cache updates its own store")
catalog:persistSetting("catalog_view_mode", "list")
assertEqual(catalog.global_flushes, 1, "ordinary catalog preferences still flush global settings")

-- Clearing the dashboard cache for another account removes it durably.
settings.catalog_dashboard_cache = nil
Runtime.flushKey(settings, "catalog_dashboard_cache")
assertEqual(load_file(dashboard_file).catalog_dashboard_cache, nil, "cleared cache is not resurrected")

-- A fresh plugin instance (no runtime keys in global settings) reattaches the
-- persisted stores without writing the legacy keys back.
local restored = { server_url = "https://other.example/api/v1" }
local restored_runtime, restored_migrated = Runtime.attach(restored)
assert(restored_runtime and restored_migrated == false, "fresh attach reads durable runtime files")
assertEqual(restored.last_sync.at, 101, "sync state survives restart")
assertEqual(restored.activity_log[1].kind, "book_sync", "activity survives restart")
assertEqual(restored.catalog_dashboard_cache, nil, "cleared dashboard cache stays cleared")
assertEqual(rawget(restored, "last_sync"), nil, "fresh table gains no runtime raw keys")

os.execute("rm -rf '" .. temp_root .. "'")
print("bookbridgegr_runtime_store_test.lua: ok")
