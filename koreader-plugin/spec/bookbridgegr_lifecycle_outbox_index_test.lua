-- Proves the lifecycle outbox keeps its directory listing and parsed metadata
-- in memory across enqueue/acknowledge/prune, updates it on each successful
-- publish, and still notices an externally rewritten metadata file.

package.path = "koreader-plugin/bookbridgegr.koplugin/?.lua;koreader-plugin/spec/?.lua;"
    .. "koreader-plugin/spec/helpers/?.lua;" .. package.path

package.loaded["datastorage"] = { getSettingsDir = function() return "/unused" end }
package.loaded["dump"] = function() return "{}" end
package.loaded["libs/libkoreader-lfs"] = {
    attributes = function() return nil end,
    dir = function() return function() end end,
}
package.loaded["util"] = {
    makePath = function() return false end,
    writeToFile = function() return false end,
}

local Outbox = require("bookbridgegr_lifecycle_outbox")
local TempFilesystem = require("helpers/temp_filesystem")

local function assertEqual(actual, expected, label)
    if actual ~= expected then
        error(string.format("%s: expected %s, got %s", label, tostring(expected), tostring(actual)))
    end
end

local fixture = TempFilesystem.new()
local list_calls, metadata_loads, payload_loads = 0, 0, 0
local now = 1000

local function load_entry(path)
    if tostring(path):find("_payload_g", 1, true) then
        payload_loads = payload_loads + 1
    else
        metadata_loads = metadata_loads + 1
    end
    local chunk = loadfile(path)
    if not chunk then return nil end
    setfenv(chunk, {})
    local ok, value = pcall(chunk)
    if not ok or type(value) ~= "table" then return nil end
    return value
end

local function open(settings_dir)
    return Outbox.open{
        settings_dir = settings_dir or fixture.path,
        now = function() return now end,
        rename = function(from, to) return fixture:rename(from, to) end,
        remove = os.remove,
        write_file = function(content, path) return fixture:write(content, path) end,
        make_path = function(path) return fixture:makePath(path) end,
        list_dir = function(path)
            list_calls = list_calls + 1
            return fixture:list(path)
        end,
        attributes = function(path, attribute) return fixture:attributes(path, attribute) end,
        load_entry = load_entry,
        serialize = function(value) return fixture:serialize(value) end,
    }
end

local function snapshot(digest, file)
    return {
        digest = digest,
        file = file,
        ts = 990,
        percentage = 0.5,
        progress = "/4/2",
        annotations = {},
        stats_ids = { 7 },
    }
end

local outbox = open()
local first = assert(outbox:enqueue(snapshot("abcdef1234", "/books/a.epub"), { reason = "close" }))
assertEqual(list_calls, 1, "first enqueue lists the directory once")
assertEqual(metadata_loads, 0, "the enqueued metadata is cached without reloading")

local rows = outbox:listMetadata()
assertEqual(#rows, 1, "the entry is listed from the index")
assertEqual(metadata_loads, 0, "listing metadata does not re-read its file")
assertEqual(list_calls, 1, "listing metadata does not re-read the directory")

local generation = first.generation
for _, phase in ipairs({ "match", "stats", "annotations", "state", "progress" }) do
    local updated = assert(outbox:acknowledge(first.id, generation, phase))
    generation = updated.generation
end
assertEqual(outbox:isComplete(outbox:readLatest(first.id)), true, "all phases are acknowledged")
assertEqual(metadata_loads, 0, "acknowledging generations uses the in-memory index")
assertEqual(list_calls, 1, "acknowledging does not rescan the directory")

local second = assert(outbox:enqueue(snapshot("beefcafe99", "/books/b.epub"), { reason = "close" }))
assertEqual(metadata_loads, 0, "enqueueing another entry needs no metadata reload")
assertEqual(list_calls, 1, "enqueueing another entry needs no directory scan")
assertEqual(outbox:status().count, 2, "both logical entries are counted")

local second_latest = assert(outbox:enqueue(snapshot("beefcafe99", "/books/b.epub"), { reason = "close" }))
assert(second_latest.generation > second.generation, "same-file enqueue creates a newer generation")
local latest_path = outbox:path(second_latest.id, second_latest.generation)
assert(fixture:write("not valid lua", latest_path), "externally corrupt the latest metadata")

local recovered = outbox:readLatest(second_latest.id)
assertEqual(recovered.generation, second.generation, "external corruption falls back to the previous generation")
assert(metadata_loads >= 1, "the changed file signature forces one reload")
local loads_after_recovery = metadata_loads
local again_latest = outbox:readLatest(second_latest.id)
assertEqual(again_latest.generation, second.generation, "fallback remains stable")
assertEqual(metadata_loads, loads_after_recovery, "the invalid replacement is not re-read every time")

-- Reopening drops the shared index; the cold scan loads one generation per
-- entry and a second list stays in memory.
list_calls, metadata_loads = 0, 0
local reopened = open(fixture.path)
local after_reopen = reopened:listMetadata()
assertEqual(#after_reopen, 2, "cold reopen finds both entries")
assertEqual(list_calls, 1, "cold reopen lists the directory once")
assert(metadata_loads >= 2 and metadata_loads <= 4, "cold reopen loads only needed metadata generations")
local loads = metadata_loads
reopened:listMetadata()
assertEqual(list_calls, 1, "warm listing does not rescan the directory")
assertEqual(metadata_loads, loads, "warm listing does not reload metadata")

fixture:cleanup()
print("bookbridgegr_lifecycle_outbox_index_test.lua: ok")
