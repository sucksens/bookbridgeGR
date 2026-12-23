--[[--
Legal notices and attribution required by the license of the original project.

The original BookOrbit plugin is distributed under the GNU Affero General
Public License v3 only with non-permissive additional terms (ADDITIONAL_TERMS.md):
every interactive UI of a modified version must show this attribution, state
that it is a modified version with its date, and not present itself as an
official BookOrbit release. These strings are legal text and are NOT translated.
]]

local Legal = {}

Legal.POWERED_BY = "Powered by BookOrbit"
Legal.COPYRIGHT = "Copyright (C) 2025-2026 neon."
Legal.CONTRIBUTORS = "Additional copyright is held by the respective BookOrbit contributors."
Legal.ORIGINAL_URL = "https://github.com/bookorbit/bookorbit"
Legal.LICENSE_LINE = "Licensed under the GNU Affero General Public License, version 3 only, with additional terms. This software is provided without warranty. You may redistribute and modify it under those terms."
Legal.MODIFIED_NOTICE = "This is a modified version of BookOrbit and is not an official BookOrbit release."
-- Fecha de esta versión modificada (bifurcación bookbridgeGR).
Legal.MODIFIED_AT = "2026-12-23"
Legal.SOURCE_LINE = "Source code of this modified version is distributed with the plugin: see LICENSE, NOTICE, ADDITIONAL_TERMS.md and UPSTREAM.md."

-- Plain-language name of the modification, shown after the date.
Legal.FORK_LINE = "Modified: " .. Legal.MODIFIED_AT .. " (bookbridgeGR fork for Grimmory)."

-- The notice as paragraphs, in display order.
function Legal.paragraphs()
    return {
        Legal.POWERED_BY,
        Legal.COPYRIGHT .. "\n" .. Legal.CONTRIBUTORS,
        "Original project: " .. Legal.ORIGINAL_URL,
        Legal.LICENSE_LINE,
        Legal.MODIFIED_NOTICE .. "\n" .. Legal.FORK_LINE,
        Legal.SOURCE_LINE,
    }
end

-- The full notice as one string (share-aware paged text).
function Legal.text()
    return table.concat(Legal.paragraphs(), "\n\n")
end

return Legal
