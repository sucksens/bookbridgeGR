--[[--
Runs a multi-request catalog operation inside one subprocess boundary.

The worker receives request(fn): it executes fn with the same (body, err,
errbody) contract as fetch and, in the real child, calls the API client inline
because runInSubprocess already owns the only fork. If a caller or spec
replaced fetch on the instance, each request still goes through that replaced
fetch so existing mocks, failure injection and request counters keep working.
]]

local RequestBatch = {}

function RequestBatch.run(catalog, text, worker, opts)
    if rawget(catalog, "fetch") ~= nil then
        local function request(fn)
            return catalog:fetch(text, fn, opts)
        end
        return worker(request, catalog.client, false)
    end
    return catalog:fetch(text, function()
        local function request(fn)
            local ok, body, err, errbody = pcall(fn)
            if not ok then return nil, tostring(body) end
            return body, err, errbody
        end
        return worker(request, catalog.client, true)
    end, opts)
end

return RequestBatch
