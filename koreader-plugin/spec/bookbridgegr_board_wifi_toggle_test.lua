-- Proves the Home Quick settings Wi-Fi button distinguishes three states:
-- radio on with a network (filled), radio on without one (middle grey), and
-- radio off (white outline with wifi-off). All three keep the same toggle
-- action, which boardToggleWifi uses to turn the radio off or on again.

package.path = "koreader-plugin/bookbridgegr.koplugin/?.lua;" .. package.path

package.loaded["gettext"] = function(text) return text end
package.loaded["datetime"] = {}
package.loaded["ffi/util"] = {
    template = function(text, ...)
        local values = { ... }
        return (text:gsub("%%(%d+)", function(index)
            return tostring(values[tonumber(index)] or "")
        end))
    end,
}
package.loaded["bookbridgegr_board_store"] = {}
package.loaded["bookbridgegr_board_data"] = {}
package.loaded["bookbridgegr_dates"] = {}
package.loaded["bookbridgegr_board_colour"] = {
    ink = function(_, grey) return grey end,
}
package.loaded["bookbridgegr_board_metrics"] = {
    INK = { black = "black", white = "white", g4 = "g4", g5 = "g5" },
    px = function(value) return value end,
    lh1 = function(value) return value end,
    lh = function(value) return value end,
}

local function node(kind, data, children)
    local item = { kind = kind, data = data or {}, children = children or {} }
    function item:getSize() return { w = 10, h = 10 } end
    function item:free() end
    return item
end

local BoardUI = {}
function BoardUI.text(value, options) return node("text", { value = value, options = options }) end
function BoardUI.icon(name, size, options) return node("icon", { name = name, size = size, options = options }) end
function BoardUI.circle(size, options, child) return node("circle", { size = size, options = options }, { child }) end
function BoardUI.hit(child, action) return node("hit", { action = action }, { child }) end
function BoardUI.vstack(options, children) return node("vstack", { options = options }, children) end
function BoardUI.hstack(options, children) return node("hstack", { options = options }, children) end
function BoardUI.spread(width, left, right) return node("spread", { width = width }, { left, right }) end
function BoardUI.flex() return node("flex") end
function BoardUI.space(width) return node("space", { width = width }) end
function BoardUI.pick(variants) return variants[1]() end
package.loaded["bookbridgegr_board_ui"] = BoardUI

G_reader_settings = { isTrue = function() return false end }

local Widgets = require("bookbridgegr_board_widgets")

local function assertEqual(actual, expected, label)
    if actual ~= expected then
        error(string.format("%s: expected %s, got %s", label, tostring(expected), tostring(actual)))
    end
end

local function findKind(widget, kind)
    if not widget then return nil end
    if widget.kind == kind then return widget end
    for _, child in ipairs(widget.children or {}) do
        local found = findKind(child, kind)
        if found then return found end
    end
end

local function findWifiHit(widget)
    if widget.kind == "hit" and widget.data.action and widget.data.action.kind == "wifi" then
        return widget
    end
    for _, child in ipairs(widget.children or {}) do
        local found = findWifiHit(child)
        if found then return found end
    end
end

local function findText(widget, value)
    if widget.kind == "text" and widget.data.value == value then return widget end
    for _, child in ipairs(widget.children or {}) do
        local found = findText(child, value)
        if found then return found end
    end
end

local function wifiButton(data, width, height)
    local tree = Widgets.W.toggles({ d = data }, width or 420, height or 140)
    local hit = assert(findWifiHit(tree), "Wi-Fi button action is present")
    local circle = assert(findKind(hit, "circle"), "Wi-Fi button has its circle")
    local icon = assert(findKind(circle, "icon"), "Wi-Fi button has its icon")
    local label = findText(tree, "Wi-Fi")
    return {
        action = hit.data.action.kind,
        bg = circle.data.options.bg,
        border = circle.data.options.border,
        border_col = circle.data.options.border_col,
        icon = icon.data.name,
        icon_col = icon.data.options.col,
        bold = label and label.data.options.b,
        label_col = label and label.data.options.col,
    }
end

local connected = wifiButton({ connected = true, wifi_on = true })
assertEqual(connected.action, "wifi", "connected button still toggles Wi-Fi")
assertEqual(connected.icon, "wifi", "connected shows the Wi-Fi waves")
assertEqual(connected.bg, "black", "connected fills the circle")
assertEqual(connected.border, 0, "connected has no outline")
assertEqual(connected.icon_col, "white", "connected uses a white icon")
assertEqual(connected.bold, true, "connected label is emphasized")

local no_network = wifiButton({ connected = false, wifi_on = true })
assertEqual(no_network.action, "wifi", "radio-on button still toggles Wi-Fi")
assertEqual(no_network.icon, "wifi", "radio on without network keeps the Wi-Fi waves")
assertEqual(no_network.bg, "g5", "radio on without network fills with the middle grey")
assertEqual(no_network.border, 0, "radio on without network is still filled")
assertEqual(no_network.icon_col, "white", "radio on without network uses a white icon")
assertEqual(no_network.bold, true, "radio on without network label is emphasized")
assert(no_network.bg ~= connected.bg, "middle state is visibly different from connected")

local off = wifiButton({ connected = false, wifi_on = false })
assertEqual(off.action, "wifi", "off button still toggles Wi-Fi")
assertEqual(off.icon, "wifi-off", "off uses the crossed-out Wi-Fi icon")
assertEqual(off.bg, "white", "off is an outlined white circle")
assert(off.border > 0, "off has an outline")
assertEqual(off.border_col, "g5", "off outline is muted")
assertEqual(off.icon_col, "g5", "off icon is muted")
assertEqual(off.bold, false, "off label is not emphasized")
assertEqual(off.label_col, "g5", "off label is muted")
assert(off.icon ~= no_network.icon, "off icon differs from the radio-on icon")
assert(off.bg ~= no_network.bg, "off fill differs from the radio-on fill")

-- Old data/builds without wifi_on fall back to the network flag.
local legacy_connected = wifiButton({ connected = true })
local legacy_off = wifiButton({ connected = false })
assertEqual(legacy_connected.bg, connected.bg, "legacy connected data keeps the connected look")
assertEqual(legacy_off.icon, "wifi-off", "legacy disconnected data keeps the off look")

-- The compact 2x2 grid keeps the same three visual states without labels.
local small_no_network = wifiButton({ connected = false, wifi_on = true, light = 50 }, 180, 140)
assertEqual(small_no_network.action, "wifi", "compact grid keeps the Wi-Fi action")
assertEqual(small_no_network.bg, "g5", "compact grid shows the middle state too")
assertEqual(small_no_network.icon, "wifi", "compact grid keeps the waves for radio on")
local small_off = wifiButton({ connected = false, wifi_on = false, light = 50 }, 180, 140)
assertEqual(small_off.bg, "white", "compact grid shows the off state")
assertEqual(small_off.icon, "wifi-off", "compact grid shows wifi-off when off")

-- The toggle action turns the radio off when it is on (even without a
-- network) and back on when it is off, refreshing the board each time.
local file = assert(io.open("koreader-plugin/bookbridgegr.koplugin/bookbridgegr_catalog_board.lua", "rb"))
local source = file:read("*a")
file:close()
local method = assert(source:match("\n(function CatalogBoard:boardToggleWifi%(.-\nend)\n"), "boardToggleWifi not found")
local radio_on = true
local calls, refreshed = {}, {}
local NetworkMgr = {
    isWifiOn = function() return radio_on end,
    toggleWifiOff = function(_, cb) table.insert(calls, "off"); radio_on = false; cb() end,
    toggleWifiOn = function(_, cb) table.insert(calls, "on"); radio_on = true; cb() end,
}
local CatalogBoard = {}
local chunk = assert(loadstring(method, "boardToggleWifi"))
setfenv(chunk, setmetatable({ CatalogBoard = CatalogBoard, NetworkMgr = NetworkMgr }, { __index = _G }))
chunk()
local board = {
    updateItems = function(_, select_number, no_recalculate)
        table.insert(refreshed, { select_number, no_recalculate })
    end,
}
CatalogBoard.boardToggleWifi(board)
assertEqual(table.concat(calls, ","), "off", "radio on turns it off")
assertEqual(radio_on, false, "radio is off after the first tap")
assertEqual(refreshed[1][1], nil, "turning off reloads the current page")
assertEqual(refreshed[1][2], true, "turning off forces a redraw")
CatalogBoard.boardToggleWifi(board)
assertEqual(table.concat(calls, ","), "off,on", "radio off turns it back on")
assertEqual(radio_on, true, "radio is on after the second tap")
assertEqual(#refreshed, 2, "turning on also refreshes the board")
-- Radio on without a network is still radio on: the tap must turn it off.
radio_on, calls = true, {}
CatalogBoard.boardToggleWifi(board)
assertEqual(table.concat(calls, ","), "off", "radio on without network turns it off")

print("bookbridgegr_board_wifi_toggle_test.lua: ok")
