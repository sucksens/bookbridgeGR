-- Proves the zero-loss request batch foundation: one fetch/subprocess boundary
-- covers dashboard, search, shelves, series paging and book detail; API runBatch
-- executes several requests inline; delivery-settings cache avoids repeated GETs
-- while invalidating on account/device/TTL changes.

package.path = "koreader-plugin/bookbridgegr.koplugin/?.lua;"
    .. "koreader-plugin/spec/?.lua;" .. package.path

package.loaded["gettext"] = function(text) return text end
package.loaded["ffi/util"] = {
    template = function(text, ...)
        local values = { ... }
        return (text:gsub("%%(%d+)", function(index)
            return tostring(values[tonumber(index)] or "")
        end))
    end,
}
package.loaded["document/documentregistry"] = {}
package.loaded["util"] = {
    trim = function(text) return tostring(text or ""):match("^%s*(.-)%s*$") end,
    fixUtf8 = function(value) return value end,
    urlEncode = function(value) return tostring(value) end,
}
for _, name in ipairs({ "device", "ui/uimanager", "datetime", "logger", "ui/network/manager",
    "ui/widget/infomessage", "bookbridgegr_board_data", "bookbridgegr_board_metrics",
    "bookbridgegr_list_data", "bookbridgegr_list_pages", "bookbridgegr_list_view" }) do
    package.loaded[name] = package.loaded[name] or {}
end

local function assertEqual(actual, expected, label)
    if actual ~= expected then
        error(string.format("%s: expected %s, got %s", label, tostring(expected), tostring(actual)))
    end
end

local function contains(list, value)
    for _, entry in ipairs(list) do if entry == value then return true end end
    return false
end

local function count(list, value)
    local n = 0
    for _, entry in ipairs(list) do if entry == value then n = n + 1 end end
    return n
end

-- ---------------------------------------------------------- API batch + cache
package.loaded["socket.http"] = {}
package.loaded["ltn12"] = {}
package.loaded["rapidjson"] = { null = {} }
package.loaded["socket"] = {}
package.loaded["socketutil"] = {}
package.loaded["bookbridgegr_transfer_policy"] = {}
package.loaded["bookbridgegr_transfer_progress"] = {}
package.loaded["bookbridgegr_wifi_session"] = { hold = function() return function() end end }
package.loaded["bookbridgegr_proxy"] = {}
local Api = require("bookbridgegr_api")

local api = Api.new{ server_url = "https://books.example/api/v1", username = "reader", userkey = "key", device_id = "device-1" }
local subprocess_calls, order = 0, {}
function api:request(method, path)
    table.insert(order, method .. " " .. path)
    return { method = method, path = path }
end
function api:runInSubprocess(fn)
    subprocess_calls = subprocess_calls + 1
    local ok, value = pcall(fn)
    if not ok then return true, { err = tostring(value) } end
    return true, { body = value }
end
local completed, result = api:runBatch(function(request)
    local first = request(function() return api:request("GET", "/one") end)
    local second = request(function() return api:request("GET", "/two") end)
    local missing, request_err = request(function() error("boom", 0) end)
    return { first = first, second = second, missing = missing, request_err = request_err }
end)
assertEqual(completed, true, "api runBatch completes")
assertEqual(subprocess_calls, 1, "one owned worker for the whole batch")
assertEqual(result.first.path, "/one", "first request result returned")
assertEqual(result.second.path, "/two", "second request result returned")
assertEqual(result.missing, nil, "failing request has no body")
assertEqual(result.request_err, "boom", "failing request error is isolated and returned")
assertEqual(#order, 2, "both endpoint calls ran in the same worker")

subprocess_calls, order = 0, {}
local batch_completed, batch_results = api:requestBatch({
    function(client) return client:request("GET", "/a") end,
    function(client) return client:request("GET", "/b") end,
}, nil)
assertEqual(batch_completed, true, "requestBatch completes")
assertEqual(subprocess_calls, 1, "requestBatch owns one worker")
assertEqual(batch_results[1].body.path, "/a", "requestBatch keeps result order (1)")
assertEqual(batch_results[2].body.path, "/b", "requestBatch keeps result order (2)")

local delivery_api = Api.new{ server_url = "https://books.example/api/v1", username = "reader", userkey = "key", device_id = "device-1" }
local get_count, put_count = 0, 0
local server_delivery = { readAloudDelivery = "audioless_epub", deviceConfigured = true }
function delivery_api:request(method, path, body)
    assert(path:find("/delivery-settings/", 1, true), "delivery endpoint requested")
    if method == "GET" then
        get_count = get_count + 1
        return server_delivery
    end
    put_count = put_count + 1
    server_delivery = { readAloudDelivery = body.readAloudDelivery, deviceConfigured = true, deviceOverride = body.readAloudDelivery }
    return server_delivery
end
local first_delivery = delivery_api:getDeliverySettings()
assertEqual(first_delivery.readAloudDelivery, "audioless_epub", "first delivery GET returns server value")
assertEqual(get_count, 1, "first delivery GET touches the network")
server_delivery = { readAloudDelivery = "original", deviceConfigured = true }
local cached_delivery = delivery_api:getDeliverySettings()
assertEqual(cached_delivery.readAloudDelivery, "audioless_epub", "fresh cache serves the previous response")
assertEqual(get_count, 1, "fresh cache avoids a second GET")
delivery_api._delivery_settings_cache.stored_at = os.time() - (Api.DELIVERY_CACHE_TTL + 10)
assertEqual(delivery_api:getDeliverySettings().readAloudDelivery, "original", "expired cache refreshes")
assertEqual(get_count, 2, "expired cache hits the network")
delivery_api.device_id = "device-2"
delivery_api:getDeliverySettings()
assertEqual(get_count, 3, "device change invalidates the cache")
delivery_api.username = "other-reader"
delivery_api:getDeliverySettings()
assertEqual(get_count, 4, "account change invalidates the cache")
assertEqual(delivery_api:setDeliverySettings("original", false).readAloudDelivery, "original", "setDeliverySettings returns the saved value")
assertEqual(put_count, 1, "setDeliverySettings performs one PUT")
assertEqual(delivery_api:getDeliverySettings().readAloudDelivery, "original", "saved response refreshes the cache")
assertEqual(get_count, 4, "reading right after a save uses the updated cache")
function delivery_api:request(method, path, body)
    if method == "PUT" then return nil, 500 end
    get_count = get_count + 1
    return server_delivery
end
local saved, save_err = delivery_api:setDeliverySettings("audioless_epub", false)
assertEqual(saved, nil, "failed save reports no body")
assertEqual(save_err, 500, "failed save reports its status")
assertEqual(delivery_api:getDeliverySettings().readAloudDelivery, "original", "failed save clears the cache")
assertEqual(get_count, 5, "after a failed save the next read asks the server")

-- --------------------------------------------------------- catalog batching
local RequestBatch = require("bookbridgegr_request_batch")
local Capabilities = require("bookbridgegr_capabilities")
local CatalogDashboard = require("bookbridgegr_catalog_dashboard")
local CatalogLists = require("bookbridgegr_catalog_lists")
local Delivery = require("bookbridgegr_delivery")

local fetch_calls = 0
local last_fetch_opts
local inside_fetch = false
local function base_fetch(_, _text, fn, opts)
    fetch_calls = fetch_calls + 1
    last_fetch_opts = opts
    local previous = inside_fetch
    inside_fetch = true
    local a, b, c = fn()
    inside_fetch = previous
    return a, b, c
end
local function new_catalog(client, fields)
    local catalog = fields or {}
    catalog.client = client
    catalog.settings = catalog.settings or {}
    return setmetatable(catalog, { __index = { fetch = base_fetch } })
end

-- RequestBatch falls back to per-request fetch when fetch is overridden on the
-- instance; default path uses one fetch.
local fallback_fetches = 0
local fallback_catalog = { client = {} }
fallback_catalog.fetch = function(_, _, fn)
    fallback_fetches = fallback_fetches + 1
    return fn()
end
local fallback_result = RequestBatch.run(fallback_catalog, "label", function(request)
    local first = request(function() return { id = 1 } end)
    local second = request(function() return { id = 2 } end)
    return { first = first, second = second }
end)
assertEqual(fallback_fetches, 2, "overridden fetch keeps one call per request")
assertEqual(fallback_result.second.id, 2, "fallback worker result is returned")

-- Dashboard: body + shelves + names in a single fetch.
local function dashboard_catalog(client, sources, names, cache)
    local catalog = new_catalog(client, { title = "bookbridgeGR", settings = { catalog_dashboard_cache = cache } })
    for name, fn in pairs(CatalogDashboard) do
        if name ~= "install" then catalog[name] = fn end
    end
    function catalog:boardSources() return sources, names end
    function catalog:persistSetting(key, value) self.settings[key] = value end
    function catalog:noteUnreachable() return false end
    function catalog:showServerError(err) self.server_error = err end
    function catalog:rootItems() return {} end
    return catalog
end
local dash_log = {}
local dash_client = {}
function dash_client:catalogDashboard() table.insert(dash_log, "dashboard"); return { continueReading = { { id = 1 } } } end
function dash_client:catalogDiscover() table.insert(dash_log, "discover"); return { discover = { { id = 2 } } } end
function dash_client:catalogDashboardSection(kind) table.insert(dash_log, "section:" .. kind); return { section = { books = { { id = 3 } } } } end
function dash_client:catalogBooks(params) table.insert(dash_log, "books:" .. tostring(params.sort)); return { items = { { id = 4 } } } end
function dash_client:catalogSection(section, params) table.insert(dash_log, "names:" .. section .. ":" .. tostring(params.size)); return { items = { { title = "Autumn Reads" }, { title = 7 } } } end
fetch_calls, last_fetch_opts = 0, nil
local dash = dashboard_catalog(dash_client,
    { random = { source = "random" }, ["recently-added"] = { source = "recently-added" }, ["in-progress"] = { source = "in-progress" } },
    { collections = true })
local dash_items, dash_context = dash:dashboardRoot({ invisible = true })
assertEqual(fetch_calls, 1, "dashboard body, shelves and names share one fetch")
assertEqual(last_fetch_opts and last_fetch_opts.invisible, true, "dashboard invisible option reaches the single fetch")
assert(dash_items and dash_context.kind == "dashboard", "dashboard context is returned")
assertEqual(dash_context.dashboard.boardShelves.random[1].id, 2, "Discover fallback fills its shelf")
assertEqual(dash_context.dashboard.boardShelves["recently-added"][1].id, 4, "catalog shelf fills its shelf")
assertEqual(dash_context.dashboard.boardShelves["in-progress"][1].id, 1, "body shelf needs no request")
assertEqual(dash_context.dashboard.boardNames.collections[1], "Autumn Reads", "name list is filtered to titles")
assertEqual(count(dash_log, "dashboard"), 1, "dashboard body requested once")
assertEqual(count(dash_log, "discover"), 1, "discover fallback requested once")
assertEqual(count(dash_log, "books:recently_added"), 1, "one catalog shelf requested once")
assertEqual(count(dash_log, "names:collections:4"), 1, "one name list requested once")

-- boardSources() reads screen/device state; it must run before the subprocess
-- fetch boundary so the child never touches Device/Screen.
local sources_inside_fetch
local order_catalog = dashboard_catalog(dash_client,
    { ["recently-added"] = { source = "recently-added" } }, { collections = true })
function order_catalog:boardSources()
    sources_inside_fetch = inside_fetch
    return { ["recently-added"] = { source = "recently-added" } }, { collections = true }
end
fetch_calls = 0
order_catalog:dashboardRoot({ invisible = true })
assertEqual(sources_inside_fetch, false, "boardSources runs before entering fetch")
assertEqual(fetch_calls, 1, "ordered dashboard still uses one batch")

-- Per-shelf failure preserves cached books and continues names in the same batch.
dash_log = {}
local failing_client = {}
function failing_client:catalogDashboard() table.insert(dash_log, "dashboard"); return { continueReading = { { id = 1 } } } end
function failing_client:catalogBooks() table.insert(dash_log, "books:fail"); return nil, 500 end
function failing_client:catalogSection() table.insert(dash_log, "names:ok"); return { items = { { title = "Winter" } } } end
fetch_calls = 0
local fail_dash = dashboard_catalog(failing_client,
    { ["recently-added"] = { source = "recently-added" } }, { collections = true },
    { boardShelves = { ["recently-added"] = { { id = 31 } } } })
local _, fail_context = fail_dash:dashboardRoot({ invisible = true })
assertEqual(fetch_calls, 1, "a failed shelf stays inside the single dashboard batch")
assertEqual(fail_context.dashboard.boardShelves["recently-added"][1].id, 31, "failed shelf keeps cached books")
assertEqual(fail_context.dashboard.boardNames.collections[1], "Winter", "names continue after a failed shelf")
assertEqual(fail_context.stale, false, "a partial shelf failure is still a fresh dashboard")

-- Cancellation during the batch stops before requesting shelves.
dash_log = {}
fetch_calls = 0
local cancel_dash = dashboard_catalog(dash_client, { ["recently-added"] = { source = "recently-added" } }, {})
local cancel_items, cancel_context = cancel_dash:dashboardRoot({ is_current = function() return false end })
assertEqual(cancel_items, nil, "superseded dashboard returns nothing")
assertEqual(cancel_context, "cancelled", "superseded dashboard reports cancellation")
assertEqual(fetch_calls, 1, "cancelled dashboard used one batch")
assertEqual(count(dash_log, "dashboard"), 1, "superseded refresh fetched the body")
assertEqual(count(dash_log, "books:recently_added"), 0, "superseded refresh fetched no shelves")

-- Search: capabilities + three stages in one fetch, stopping on the first stage
-- that fails.
local function lists_catalog(client)
    local catalog = new_catalog(client, {})
    for name, fn in pairs(CatalogLists) do
        if name ~= "install" and type(fn) == "function" then catalog[name] = fn end
    end
    function catalog:recordRecentSearch() end
    function catalog:askOrAnswer(fn) return fn() end
    function catalog:withLoading(_, fn) return fn() end
    function catalog:showSearchPage(q, results) self.shown = { q = q, results = results } end
    function catalog:requestFailed(err) self.failed = { err = err } end
    function catalog:showShelvesPage(shelves) self.shelves = shelves end
    return catalog
end
local search_log, fail_search_section = {}, nil
local search_client = {}
function search_client:getPluginVersion() table.insert(search_log, "version"); return { capabilities = { "catalogListsV2" } } end
function search_client:catalogSection(section, params)
    table.insert(search_log, "section:" .. section .. ":" .. tostring(params.size))
    if fail_search_section == section then return nil, 500 end
    return { items = { { title = section .. " hit" } } }
end
function search_client:catalogBooks(params)
    table.insert(search_log, "books:" .. tostring(params.size))
    return { items = { { id = 9, title = "Dune" } }, total = 1 }
end
Capabilities.reset()
fetch_calls = 0
local search = lists_catalog(search_client)
search:listSearch(" dune ", {})
assertEqual(fetch_calls, 1, "search capabilities and stages share one fetch")
assertEqual(search_log[1], "version", "search discovers capabilities first")
assertEqual(search_log[2], "section:authors:12", "authors search uses v2 size")
assertEqual(search_log[3], "section:series:12", "series search uses v2 size")
assertEqual(search_log[4], "books:48", "books search uses 48 results")
assertEqual(search.shown.q, "dune", "search trims the query")
assertEqual(search.shown.results.books[1].id, 9, "search returns books")
assertEqual(Capabilities.cached(search_client).catalogListsV2, true, "parent records searched capabilities")
local before_second = #search_log
fetch_calls = 0
search:listSearch("dune", {})
assertEqual(fetch_calls, 1, "second search still uses one fetch")
local version_again = false
for i = before_second + 1, #search_log do if search_log[i] == "version" then version_again = true end end
assertEqual(version_again, false, "cached capabilities are not fetched again")

Capabilities.reset()
fail_search_section = "series"
search_log = {}
fetch_calls = 0
local failing_search = lists_catalog(search_client)
failing_search:listSearch("dune", {})
assertEqual(fetch_calls, 1, "failing search still uses one fetch")
assertEqual(#search_log, 3, "search stops after the failing stage")
assertEqual(search_log[3], "section:series:12", "series stage was the failing one")
assertEqual(failing_search.failed.err, 500, "search reports the failing stage error")
assertEqual(failing_search.shown, nil, "failed search does not show partial results")

-- Shelves: three sections in one fetch, stopping on failure.
Capabilities.reset()
local shelf_log, fail_shelf = {}, nil
local shelf_client = {}
function shelf_client:catalogSection(section)
    table.insert(shelf_log, section)
    if fail_shelf == section then return nil, 503 end
    return { items = { { title = section } } }
end
fetch_calls = 0
local shelves = lists_catalog(shelf_client)
shelves:loadShelves({})
assertEqual(fetch_calls, 1, "three shelf sections share one fetch")
assertEqual(table.concat(shelf_log, ","), "libraries,collections,smart-scopes", "shelf sections keep their order")
assertEqual(shelves.shelves.libraries[1].title, "libraries", "shelf entries are shown")
fail_shelf = "collections"
shelf_log = {}
fetch_calls = 0
local failing_shelves = lists_catalog(shelf_client)
failing_shelves:loadShelves({})
assertEqual(fetch_calls, 1, "failing shelves use one fetch")
assertEqual(table.concat(shelf_log, ","), "libraries,collections", "failure stops later shelf requests")
assertEqual(failing_shelves.failed.err, 503, "shelf failure keeps its error")

-- Series completion: remaining pages in one fetch with the same errors.
local series_log, fail_page = {}, nil
local series_client = {}
function series_client:catalogBooks(query)
    table.insert(series_log, query.page)
    if fail_page == query.page then return nil, "timeout" end
    local first = (query.page - 1) * 100 + 1
    local last = math.min(135, first + 99)
    local items = {}
    for id = first, last do table.insert(items, { id = id, title = string.format("Volume %03d", id) }) end
    return { items = items, total = 135, page = query.page, size = 100, hasNext = last < 135 }
end
local first_page = series_client:catalogBooks({ page = 1 })
series_log = {}
fetch_calls = 0
local series_catalog = lists_catalog(series_client)
local complete = assert(series_catalog:listFetchCompleteSeries({ page = 1, size = 100, seriesId = 42, sort = "title" }, first_page, "Series"))
assertEqual(fetch_calls, 1, "all extra series pages share one fetch")
assertEqual(table.concat(series_log, ","), "2", "series requests only the missing page")
assertEqual(#complete.items, 135, "series union keeps every book")
assertEqual(complete.hasNext, false, "series union is complete")
fail_page = 2
series_log = {}
fetch_calls = 0
local partial, partial_err = series_catalog:listFetchCompleteSeries({ page = 1, size = 100, seriesId = 42, sort = "title" }, first_page, "Series")
assertEqual(partial, nil, "failed extra page returns no partial series")
assertEqual(partial_err, "timeout", "failed extra page keeps its exact error")
assertEqual(fetch_calls, 1, "failed series paging still used one fetch")

-- fetchBookPage default path: first page + extra pages in one fetch.
series_log = {}
fetch_calls = 0
local book_client = {}
function book_client:catalogBooks(query)
    table.insert(series_log, query.page)
    local first = (query.page - 1) * 100 + 1
    local last = math.min(135, first + 99)
    local items = {}
    for id = first, last do table.insert(items, { id = id, title = string.format("Volume %03d", id) }) end
    return { items = items, total = 135, page = query.page, size = 100, hasNext = last < 135 }
end
local page_catalog = new_catalog(book_client, {})
function page_catalog:listDefaultSort() return "title", nil end
function page_catalog:effectiveOrder(query) return query.order or "asc" end
function page_catalog:listEnsureCapabilities() end
function page_catalog:listBookPageSize() return 100 end
function page_catalog:listDecorateBookQuery(query) query.decorated = true end
function page_catalog:withUnsentChanges(items) self.unsent = #(items or {}) end
function page_catalog:showBookPage(body, query, title) self.shown_page = { body = body, query = query, title = title } end
function page_catalog:requestFailed(err) self.failed_page = err end
function page_catalog:loadBooks() self.retried = true end
local catalog_source = assert(io.open("koreader-plugin/bookbridgegr.koplugin/bookbridgegr_catalog.lua", "rb")):read("*a")
local fetch_book_page_src = assert(catalog_source:match("(function bookbridgeGRCatalog:fetchBookPage.-\nend)"))
local page_env = setmetatable({
    bookbridgeGRCatalog = page_catalog,
    CatalogLists = CatalogLists,
    RequestBatch = RequestBatch,
    cloneParams = function(params)
        local copy = {}
        for key, value in pairs(params or {}) do copy[key] = value end
        return copy
    end,
    T = package.loaded["ffi/util"].template,
    _ = function(text) return text end,
}, { __index = _G })
assert(setfenv(assert(loadstring(fetch_book_page_src)), page_env))()
page_catalog:fetchBookPage({ seriesId = 42 }, "Series", false, {})
assertEqual(fetch_calls, 1, "first book page and series completion share one fetch")
assertEqual(table.concat(series_log, ","), "1,2", "fetchBookPage asks for first and next series pages")
assertEqual(#page_catalog.shown_page.body.items, 135, "fetchBookPage shows the complete series")
assertEqual(page_catalog.shown_page.query.decorated, true, "query decoration stays in the parent before the batch")
assertEqual(page_catalog.unsent, 135, "unsent changes see every joined item")

-- Book detail: delivery preference + catalogBook in one fetch.
for _, name in ipairs({ "bookbridgegr_state_manager", "bookbridgegr_download_root",
    "bookbridgegr_download_transfer", "bookbridgegr_download_sheet", "bookbridgegr_toast",
    "libs/libkoreader-lfs", "bookbridgegr_catalog_util" }) do
    package.loaded[name] = package.loaded[name] or {}
end
local CatalogDownload = require("bookbridgegr_catalog_download")
local function detail_catalog(client, opts)
    opts = opts or {}
    local catalog = new_catalog(client, { persisted = {} })
    CatalogDownload.install(catalog)
    function catalog.outOfReach(err) return err == "timeout" end
    function catalog:persistSetting(key, value)
        self.settings[key] = value
        self.persisted[#self.persisted + 1] = { key = key, value = value }
    end
    return catalog
end
local function detail_client(opts)
    opts = opts or {}
    local client = { server_url = "https://books.example/api/v1", username = "reader", device_id = "dev" }
    client.calls = {}
    function client:getPluginVersion()
        table.insert(self.calls, "version")
        return { capabilities = { "readAloudDeliveryVariants", "readAloudDeliverySettings" } }
    end
    function client:getDeliverySettings()
        table.insert(self.calls, "getDelivery")
        if opts.delivery_error then return nil, opts.delivery_error end
        return { readAloudDelivery = opts.delivery or "audioless_epub", deviceConfigured = true }
    end
    function client:setDeliverySettings(variant)
        table.insert(self.calls, "setDelivery")
        return { readAloudDelivery = variant, deviceConfigured = true }
    end
    function client:catalogBook(id, variant)
        table.insert(self.calls, "book:" .. tostring(variant))
        if opts.book_error then return nil, opts.book_error end
        return { id = id, variant = variant }
    end
    return client
end
Capabilities.reset()
fetch_calls = 0
local detail_client_one = detail_client({})
local detail = detail_catalog(detail_client_one)
local book = detail:fetchDeliveryBook(1, nil, "Opening")
assertEqual(fetch_calls, 1, "delivery preference and catalogBook share one fetch")
assertEqual(table.concat(detail_client_one.calls, ","), "version,getDelivery,book:audioless_epub", "detail resolves delivery then fetches the book with its variant")
assertEqual(book.id, 1, "detail returns the book")
assertEqual(detail_client_one.delivery_settings.readAloudDelivery, "audioless_epub", "parent retains delivery state")
local key = "https://books.example/api/v1|reader"
assertEqual(detail.settings.catalog_delivery_server_profiles[key], "audioless_epub", "parent persists the server preference")

detail_client_one.calls = {}
fetch_calls = 0
local overridden = detail:fetchDeliveryBook(2, "original", "Opening")
assertEqual(fetch_calls, 1, "override detail still uses one fetch")
assertEqual(table.concat(detail_client_one.calls, ","), "book:original", "explicit override skips the delivery GET")
assertEqual(overridden.variant, "original", "override variant is used for the book")

Capabilities.reset()
local delivery_error_client = detail_client({ delivery_error = "timeout" })
Capabilities.remember(delivery_error_client, { capabilities = { "readAloudDeliveryVariants", "readAloudDeliverySettings" } })
fetch_calls = 0
local error_detail, detail_err = detail_catalog(delivery_error_client):fetchDeliveryBook(3)
assertEqual(fetch_calls, 1, "delivery error uses one fetch")
assertEqual(detail_err, "timeout", "unreachable delivery cause is passed through")
assertEqual(table.concat(delivery_error_client.calls, ","), "getDelivery", "delivery error does not fetch the book")

Capabilities.reset()
local book_error_client = detail_client({ book_error = 404, delivery = "original" })
Capabilities.remember(book_error_client, { capabilities = { "readAloudDeliveryVariants", "readAloudDeliverySettings" } })
fetch_calls = 0
local maybe_book, book_err = detail_catalog(book_error_client):fetchDeliveryBook(4)
assertEqual(maybe_book, nil, "book failure returns no detail")
assertEqual(book_err, 404, "book failure keeps its HTTP status")
assertEqual(book_error_client.delivery_settings.readAloudDelivery, "original", "delivery state applies even when the book request fails")

print("bookbridgegr_request_batch_test.lua: ok")
