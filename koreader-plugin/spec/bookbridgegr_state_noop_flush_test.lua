-- Proves a sync flush with no new state does not rewrite the state file, while
-- direct table mutations (the way sync workflows update books) are still saved
-- and a real write still publishes a new StateManager generation.

package.path = "koreader-plugin/bookbridgegr.koplugin/?.lua;"
    .. "koreader-plugin/spec/?.lua;" .. package.path

local function deepCopy(value)
    if type(value) ~= "table" then return value end
    local copy = {}
    for key, item in pairs(value) do copy[deepCopy(key)] = deepCopy(item) end
    return copy
end

local disk = { books = {}, unmatched = {}, files = {}, statsRows = {}, global = {} }
local flushes = 0
local fail_flush = false
local parses = 0

package.loaded["datastorage"] = {
    getSettingsDir = function() return "/tmp/bookbridgegr-noop-flush-test" end,
}
package.loaded["luasettings"] = {
    open = function(_, file)
        parses = parses + 1
        local data = deepCopy(disk)
        return {
            file = file,
            data = data,
            readSetting = function(self, key, default)
                if self.data[key] == nil then self.data[key] = deepCopy(default) end
                return self.data[key]
            end,
            atomicFlush = function(self)
                if fail_flush then error("disk full") end
                flushes = flushes + 1
                disk = deepCopy(self.data)
                return true
            end,
        }
    end,
}
package.loaded["dump"] = function() return "{}" end
package.loaded["ffi/util"] = { fsyncOpenedFile = function() end, fsyncDirectory = function() end }
package.loaded["libs/libkoreader-lfs"] = {
    attributes = function(path, attribute)
        return attribute == "mode" and "file" or { mode = "file" }
    end,
}

local State = require("bookbridgegr_state")
local StateManager = require("bookbridgegr_state_manager")

local function assertEqual(actual, expected, label)
    if actual ~= expected then
        error(string.format("%s: expected %s, got %s", label, tostring(expected), tostring(actual)))
    end
end

-- Raw state: unchanged flush is a no-op, a changed value is saved, and a
-- mutation reverted before flush equals the persisted snapshot again.
local raw = State.open()
local before = flushes
raw:flush()
assertEqual(flushes, before, "unchanged raw state does not rewrite its file")
raw.global.marker = "first"
raw:flush()
assertEqual(flushes, before + 1, "changed raw state writes once")
assertEqual(disk.global.marker, "first", "changed field is persisted")
raw:flush()
assertEqual(flushes, before + 1, "second unchanged flush writes nothing")
raw.global.marker = "temporary"
raw.global.marker = "first"
raw:flush()
assertEqual(flushes, before + 1, "reverting a field to the persisted value writes nothing")

-- StateManager sessions compare against their scoped base before touching disk.
StateManager.reset()
flushes = 0
StateManager.mutate(function() end)
assertEqual(flushes, 0, "empty mutation writes nothing")

StateManager.mutate(function(current)
    current.global.marker = "manager"
end)
assertEqual(flushes, 1, "real mutation still flushes once")
local generation = StateManager.generation()

local session = StateManager.session({ digests = { "aaa" }, files = { "/books/a.epub" }, global = false })
session:flush()
assertEqual(flushes, 1, "unchanged session flush writes nothing")
assertEqual(StateManager.generation(), generation, "unchanged flush does not publish a generation")

session.books.aaa = { bookId = 1, fileId = 11, file = "/books/a.epub" }
session.files["/books/a.epub"] = "aaa"
session:flush()
assertEqual(flushes, 2, "direct session table mutations flush once")
assertEqual(disk.books.aaa.bookId, 1, "direct mutation is persisted")
assertEqual(disk.files["/books/a.epub"], "aaa", "scoped file mutation is persisted")
local written_generation = StateManager.generation()
assert(written_generation > generation, "real flush publishes a new generation")

session:flush()
assertEqual(flushes, 2, "repeat flush of the same session writes nothing")
assertEqual(StateManager.generation(), written_generation, "repeat no-op flush keeps the generation")

flushes = 0
StateManager.mutate(function(outer)
    StateManager.mutate(function() end)
end)
assertEqual(flushes, 0, "nested no-op mutations still write nothing")

-- A failed real write is still reported and rolled back; recovery works.
fail_flush = true
local ok = pcall(function()
    StateManager.mutate(function(current) current.global.bad = true end)
end)
fail_flush = false
assertEqual(ok, false, "failed flush propagates")
assertEqual(disk.global.bad, nil, "failed write does not reach disk")
StateManager.mutate(function(current) current.global.recovered = true end)
assertEqual(disk.global.recovered, true, "later mutation recovers after a failed write")

print("bookbridgegr_state_noop_flush_test.lua: ok")
