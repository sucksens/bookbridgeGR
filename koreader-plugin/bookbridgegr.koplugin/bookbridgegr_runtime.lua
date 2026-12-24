--[[--
Persistent runtime data kept apart from KOReader's global settings.

Sync/status events and the dashboard cache change on every refresh, while the
reader's preferences in settings.reader.lua stay small and rarely written.
This store keeps those runtime fields in their own atomically published files
and lets the plugin's existing settings table route them transparently through
a metatable, so callers keep using settings.last_sync, settings.activity_log
or settings.catalog_dashboard_cache exactly as before.

Nothing here runs at require time: datastorage, luasettings and ffi helpers are
loaded only when the plugin attaches an existing settings table.
]]

local Runtime = {}
local ATTACHED = "__bookbridgegr_runtime"

local STATE_FILE = "bookbridgegr_runtime.lua"
local DASHBOARD_FILE = "bookbridgegr_dashboard_cache.lua"

-- Runtime fields and the store that owns each one. Keeping dashboard cache in
-- its own file prevents a small activity entry from rewriting a large cache.
local KEY_TARGET = {
    activity_log = "state",
    last_sync = "state",
    last_error = "state",
    last_highlight_sync = "state",
    catalog_dashboard_cache = "dashboard",
    catalog_dashboard_cache_section = "dashboard",
}

Runtime.STATE_FILE = STATE_FILE
Runtime.DASHBOARD_FILE = DASHBOARD_FILE
Runtime.KEY_TARGET = KEY_TARGET

local function safeRequire(name)
    local ok, value = pcall(require, name)
    if ok then return value end
end

local function deepCopy(value)
    if type(value) ~= "table" then return value end
    local copy = {}
    for key, item in pairs(value) do
        copy[deepCopy(key)] = deepCopy(item)
    end
    return copy
end

-- Follows bookbridgegr_state.lua's atomic publication: write a temporary file,
-- fsync it, keep the previous generation as .old and rename into place. A
-- crash leaves either the old readable file or the complete new one.
local function writeStoreFile(file, data)
    local dump = safeRequire("dump")
    if not dump then return nil, "dump_unavailable" end
    local lfs = safeRequire("libs/libkoreader-lfs")
    local ffiutil = safeRequire("ffi/util")
    local temp = file .. ".bookbridgegr.tmp"
    local backup = file .. ".old"
    os.remove(temp)

    local ok, serialized = pcall(dump, data, nil, true)
    if not ok or type(serialized) ~= "string" then return nil, "serialize_failed" end
    serialized = "-- " .. temp .. "\nreturn " .. serialized .. "\n"

    local out, open_err = io.open(temp, "wb")
    if not out then return nil, tostring(open_err or "open_failed") end
    local written, write_err = out:write(serialized)
    if not written then
        out:close()
        os.remove(temp)
        return nil, tostring(write_err or "write_failed")
    end
    local flushed, flush_err = out:flush()
    if not flushed then
        out:close()
        os.remove(temp)
        return nil, tostring(flush_err or "flush_failed")
    end
    if ffiutil and ffiutil.fsyncOpenedFile then
        local synced, sync_err = pcall(ffiutil.fsyncOpenedFile, out)
        local closed, close_err = out:close()
        if not synced or not closed then
            os.remove(temp)
            return nil, tostring(sync_err or close_err or "sync_failed")
        end
    else
        out:close()
    end

    local had_current = lfs and lfs.attributes(file, "mode") == "file"
    if had_current then
        local backed_up, backup_err = os.rename(file, backup)
        if not backed_up then
            os.remove(temp)
            return nil, tostring(backup_err or "backup_failed")
        end
    end
    local published, publish_err = os.rename(temp, file)
    if not published then
        if had_current then os.rename(backup, file) end
        os.remove(temp)
        return nil, tostring(publish_err or "publish_failed")
    end
    if ffiutil and ffiutil.fsyncDirectory then pcall(ffiutil.fsyncDirectory, file) end
    return true
end

local function openStore(path)
    local LuaSettings = safeRequire("luasettings")
    if not LuaSettings then return nil end
    local ok, settings = pcall(LuaSettings.open, LuaSettings, path)
    if not ok or type(settings) ~= "table" then return nil end
    if type(settings.data) ~= "table" then settings.data = {} end
    return {
        file = path,
        data = settings.data,
        dirty = false,
    }
end

local function flushStore(store)
    if not store or not store.dirty then return true end
    local ok, err = writeStoreFile(store.file, store.data)
    if not ok then return nil, err end
    store.dirty = false
    return true
end

function Runtime.open()
    local DataStorage = safeRequire("datastorage")
    if not DataStorage or not DataStorage.getSettingsDir then return nil end
    local dir = DataStorage:getSettingsDir()
    if type(dir) ~= "string" or dir == "" then return nil end
    local state = openStore(dir .. "/" .. STATE_FILE)
    local dashboard = openStore(dir .. "/" .. DASHBOARD_FILE)
    if not state or not dashboard then return nil end
    return {
        stores = { state = state, dashboard = dashboard },
    }
end

local RuntimeMethods = {}
RuntimeMethods.__index = RuntimeMethods

function RuntimeMethods:isKey(key)
    return KEY_TARGET[key] ~= nil
end

function RuntimeMethods:get(key)
    local target = KEY_TARGET[key]
    if not target then return nil end
    return self.stores[target].data[key]
end

function RuntimeMethods:set(key, value)
    local target = KEY_TARGET[key]
    if not target then return end
    local store = self.stores[target]
    -- The assignment may carry the same table the caller just mutated
    -- in place (Activity.record reassigns its log after editing it), so any
    -- non-nil write marks the store dirty even when references are equal.
    if value == nil and store.data[key] == nil then return end
    store.data[key] = value
    store.dirty = true
end

function RuntimeMethods:flushTarget(target)
    local store = self.stores[target]
    if not store then return true end
    return flushStore(store)
end

function RuntimeMethods:flushKey(key)
    local target = KEY_TARGET[key]
    if not target then return true end
    return self:flushTarget(target)
end

function RuntimeMethods:flushAll()
    local first_err
    for _, target in ipairs({ "state", "dashboard" }) do
        local ok, err = self:flushTarget(target)
        if not ok and not first_err then first_err = err end
    end
    if first_err then return nil, first_err end
    return true
end

function RuntimeMethods:hasDirty()
    return self.stores.state.dirty or self.stores.dashboard.dirty
end

function RuntimeMethods:copy()
    return deepCopy(self.stores.state.data)
end

function RuntimeMethods:debugData()
    return {
        state = deepCopy(self.stores.state.data),
        dashboard = deepCopy(self.stores.dashboard.data),
    }
end

-- Attaches the runtime store to a settings table. Runtime keys already present
-- in the old table are copied to the new store and persisted first; only after
-- that succeeds are they removed from the old table. Returns runtime, migrated
-- where migrated is true when global settings still need one flush to drop the
-- old keys.
function Runtime.attach(settings, seed)
    if type(settings) ~= "table" then return nil, false end
    local existing = getmetatable(settings)
    if existing and existing[ATTACHED] then
        return existing[ATTACHED], false
    end

    local ok, runtime = pcall(Runtime.open)
    if not ok or not runtime then return nil, false end
    setmetatable(runtime, RuntimeMethods)

    local migrated = false
    local function adopt(key, value)
        if value == nil then return false end
        local target = KEY_TARGET[key]
        if not target then return false end
        local store = runtime.stores[target]
        if store.data[key] == nil then
            store.data[key] = value
            store.dirty = true
            return true
        end
        return false
    end

    for key in pairs(KEY_TARGET) do
        local value = rawget(settings, key)
        if value ~= nil then
            adopt(key, value)
            migrated = true
        end
    end
    if type(seed) == "table" then
        for key, value in pairs(seed) do
            if KEY_TARGET[key] then adopt(key, value) end
        end
    end

    if runtime:hasDirty() then
        local saved = runtime:flushAll()
        if not saved then return nil, false end
    end

    -- Only after the runtime copy is durable remove the runtime keys from the
    -- global settings table, so a crash cannot lose either generation.
    for key in pairs(KEY_TARGET) do
        if rawget(settings, key) ~= nil then rawset(settings, key, nil) end
    end

    local old_index = existing and existing.__index
    local old_newindex = existing and existing.__newindex
    local mt = {
        [ATTACHED] = runtime,
        __index = function(table_, key)
            if KEY_TARGET[key] then return runtime:get(key) end
            if type(old_index) == "function" then return old_index(table_, key) end
            if type(old_index) == "table" then return old_index[key] end
            return nil
        end,
        __newindex = function(table_, key, value)
            if KEY_TARGET[key] then
                runtime:set(key, value)
                return
            end
            if type(old_newindex) == "function" then
                old_newindex(table_, key, value)
            else
                rawset(table_, key, value)
            end
        end,
    }
    if existing then
        for key, value in pairs(existing) do
            if mt[key] == nil then mt[key] = value end
        end
    end
    setmetatable(settings, mt)
    return runtime, migrated
end

function Runtime.attached(settings)
    if type(settings) ~= "table" then return nil end
    local mt = getmetatable(settings)
    return mt and mt[ATTACHED] or nil
end

function Runtime.flushKey(settings, key)
    local runtime = Runtime.attached(settings)
    if not runtime then return nil end
    return runtime:flushKey(key)
end

function Runtime.flushAll(settings)
    local runtime = Runtime.attached(settings)
    if not runtime then return nil end
    return runtime:flushAll()
end

return Runtime
