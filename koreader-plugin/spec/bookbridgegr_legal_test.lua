-- Attribution and legal notices required by the license of the original
-- BookOrbit plugin: the Powered by BookOrbit line, copyright, original
-- project, license with additional terms, and the modified-version notice
-- with a date. They must stay verbatim (they are not translated).

package.path = "koreader-plugin/bookbridgegr.koplugin/?.lua;" .. package.path

local Legal = require("bookbridgegr_legal")

local function contains(haystack, needle, label)
    if not string.find(haystack, needle, 1, true) then
        error(string.format("%s: missing %q", label, needle))
    end
end

local text = Legal.text()

assert(Legal.POWERED_BY == "Powered by BookOrbit", "the exact Powered by BookOrbit line")
contains(text, "Powered by BookOrbit", "full text")
contains(text, "Copyright (C) 2025-2026 neon.", "full text")
contains(text, "Additional copyright is held by the respective BookOrbit contributors.", "full text")
contains(text, "https://github.com/bookorbit/bookorbit", "original project link")
contains(text, "GNU Affero General Public License, version 3 only, with additional terms", "license")
contains(text, "This software is provided without warranty", "warranty disclaimer")
contains(text, "You may redistribute and modify it under those terms", "redistribution terms")
contains(text, "This is a modified version of BookOrbit and is not an official BookOrbit release.", "modified-version notice")
assert(string.find(text, "Modified: 2026%-12%-23"), "modification date")
contains(text, "bookbridgeGR", "fork name")

-- The notice is built from paragraphs, joined by blank lines.
local paragraphs = Legal.paragraphs()
assert(type(paragraphs) == "table" and #paragraphs >= 6, "paragraph list")
assert(paragraphs[1] == "Powered by BookOrbit", "the attribution comes first and prominent")

print("bookbridgegr_legal_test.lua: ok")
