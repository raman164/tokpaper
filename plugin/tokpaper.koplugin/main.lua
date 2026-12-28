-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Copyright (C) 2026 TokPaper contributors
--[[--
TokPaper: shows PNG dashboard screens rendered by a TokPaper server, full-screen.

Flow: Tools > TokPaper > Start dashboard
  1. GET <server>/api/screens.json            -> list of screen names + refresh_s
  2. GET <server>/screen/<name>.png?w=&h=...  -> PNG sized to this device's screen
  3. show it with an ImageWidget, re-fetch periodically.

Controls: tap right third = next screen, left third = previous, middle = close (Front door: live video in the browser, Android);
swipe left/right = next/previous; Back key closes.

Everything that can fail (network, decoding, drawing) runs under pcall so the plugin
can never take the reader down. No shell commands are used anywhere.
]]

local Blitbuffer = require("ffi/blitbuffer")
local CenterContainer = require("ui/widget/container/centercontainer")
local DataStorage = require("datastorage")
local Device = require("device")
local FrameContainer = require("ui/widget/container/framecontainer")
local Geom = require("ui/geometry")
local GestureRange = require("ui/gesturerange")
local ImageWidget = require("ui/widget/imagewidget")
local InputContainer = require("ui/widget/container/inputcontainer")
local InputDialog = require("ui/widget/inputdialog")
local Notification = require("ui/widget/notification")
local ButtonDialog = require("ui/widget/buttondialog")
local InfoMessage = require("ui/widget/infomessage")
local ConfirmBox = require("ui/widget/confirmbox")
local Event = require("ui/event")
local PluginShare = require("pluginshare")
local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local logger = require("logger")
local _ = require("gettext")
local Screen = Device.screen

-- ---------------------------------------------------------------------------
-- Settings (G_reader_settings keys, see CONTRACT section 17)
-- ---------------------------------------------------------------------------
local KEY_URL, KEY_THEME = "tokpaper_server_url", "tokpaper_theme"
local KEY_ROTATE, KEY_FULL = "tokpaper_rotate_s", "tokpaper_full_refresh_every"
local KEY_ORIENT, KEY_AUTOSTART = "tokpaper_orientation", "tokpaper_autostart"

local THEMES = { "auto", "dark", "paper", "paper-color" }
local ROTATE_CHOICES = { { 0, _("Off") }, { 30, _("30 s") }, { 60, _("60 s") }, { 120, _("2 min") }, { 300, _("5 min") } }
local FULL_CHOICES = { 1, 5, 10, 20, 50 }
local ORIENT_CHOICES = { { "auto", _("Auto") }, { "landscape", _("Landscape") }, { "portrait", _("Portrait") } }

local function getUrl() return G_reader_settings:readSetting(KEY_URL) or "" end
local function getRotate() return tonumber(G_reader_settings:readSetting(KEY_ROTATE)) or 0 end
local function getFullEvery() return tonumber(G_reader_settings:readSetting(KEY_FULL)) or 10 end

-- Resolve "auto" to a concrete server theme for this device.
local function effectiveTheme()
    local t = G_reader_settings:readSetting(KEY_THEME) or "auto"
    if t ~= "auto" then return t end
    if Device:isAndroid() then return "dark" end
    if Device:hasColorScreen() then return "paper-color" end
    return "paper"
end

-- Turn whatever the user typed into "http://host:port" (no trailing slash).
local function normalizeUrl(s)
    s = (s or ""):gsub("^%s+", ""):gsub("%s+$", "")
    if s == "" then return "" end
    if not s:match("^https?://") then s = "http://" .. s end
    return (s:gsub("/+$", ""))
end

-- ---------------------------------------------------------------------------
-- Small helpers
-- ---------------------------------------------------------------------------

-- Non-blocking toast (disappears on its own, never grabs input).
local function notify(text)
    pcall(function() UIManager:show(Notification:new{ text = text, timeout = 4 }) end)
end

local function jsonEncode(t)
    local ok, rj = pcall(require, "rapidjson")
    if ok and type(rj) == "table" and rj.encode then return rj.encode(t) end
    return require("json").encode(t)
end

local function jsonDecode(str)
    local ok, rj = pcall(require, "rapidjson")
    if ok and type(rj) == "table" and rj.decode then return rj.decode(str) end
    return require("json").decode(str)
end

-- Current battery as a query string suffix ("&bat=80&chg=0"), or "" when unknown.
local function batteryQuery()
    if not Device:hasBattery() then return "" end
    local ok, q = pcall(function()
        local pd = Device:getPowerDevice()
        local cap = pd:getCapacity()
        if not cap then return "" end
        local chg = pd:isCharging() and 1 or 0
        return string.format("&bat=%d&chg=%d", math.max(0, math.min(100, math.floor(cap))), chg)
    end)
    return ok and q or ""
end

-- HTTP GET with short timeouts. Returns body, nil on success; nil, "reason" otherwise.
-- A non-200 answer yields the first line of the server's text body as the reason.
local function httpGet(url)
    local ok, result, err, status = pcall(function()
        local socketutil = require("socketutil")
        local ltn12 = require("ltn12")
        local http = url:match("^https") and require("ssl.https") or require("socket.http")
        local chunks = {}
        socketutil:set_timeout(5, 15)           -- block timeout, total timeout (seconds)
        local _r, code = http.request{ url = url, sink = socketutil.table_sink(chunks) }
        socketutil:reset_timeout()
        local body = table.concat(chunks)
        if code ~= 200 then
            if type(code) == "number" then
                local line = body:match("^[^\r\n]+") or ""
                return nil, string.format("HTTP %d %s", code, line:sub(1, 80)), code
            end
            return nil, tostring(code)
        end
        return body, nil
    end)
    pcall(function() require("socketutil"):reset_timeout() end)
    if not ok then return nil, tostring(result) end
    return result, err, status
end

-- POST a JSON body. Returns the numeric HTTP status (nil on network failure) and the reply body.
local function httpPostJson(url, json_body)
    local ok, code, body = pcall(function()
        local socketutil = require("socketutil")
        local ltn12 = require("ltn12")
        local http = url:match("^https") and require("ssl.https") or require("socket.http")
        local chunks = {}
        socketutil:set_timeout(5, 15)
        local _r, c = http.request{
            url = url, method = "POST",
            headers = {
                ["Content-Type"] = "application/json",
                ["Content-Length"] = tostring(#json_body),
                ["X-TokPaper"] = "1",          -- required by the server (blocks cross-site browser posts)
            },
            source = ltn12.source.string(json_body),
            sink = socketutil.table_sink(chunks),
        }
        socketutil:reset_timeout()
        return c, table.concat(chunks)
    end)
    pcall(function() require("socketutil"):reset_timeout() end)
    if not ok then return nil, tostring(code) end
    return tonumber(code), body
end

-- Short non-blocking-ish message (auto-closes after 2 s).
local function briefMessage(text)
    pcall(function() UIManager:show(InfoMessage:new{ text = text, timeout = 2 }) end)
end

-- ---------------------------------------------------------------------------
-- The full-screen dashboard widget
-- ---------------------------------------------------------------------------
-- Rotate the screen to `mode` (a Screen.DEVICE_ROTATED_* constant). The SetRotationMode
-- event makes the file manager / reader underneath relayout (as KOReader's own rotation does);
-- calling Screen:setRotationMode directly afterwards guarantees the framebuffer really changed.
local last_rot_log
local function logRotation(want)  -- want: optional target mode (nil = just state)
    pcall(function()
        local line = string.format("TokPaper: rotation want=%s mode=%s size=%dx%d", tostring(want),
            tostring(Screen:getRotationMode()), Screen:getWidth(), Screen:getHeight())
        if line ~= last_rot_log then last_rot_log = line; logger.info(line) end
    end)
end

local function setRotation(mode)
    logRotation(mode)
    pcall(function()
        if Screen:getRotationMode() ~= mode then
            UIManager:broadcastEvent(Event:new("SetRotationMode", mode))
            if Screen:getRotationMode() ~= mode then Screen:setRotationMode(mode) end
        end
    end)
end

-- True when the real screen shape matches the configured orientation (mode number alone is not trusted).
local function shapeOk()
    local o = G_reader_settings:readSetting(KEY_ORIENT) or "auto"
    local w, h = Screen:getWidth(), Screen:getHeight()
    if o == "landscape" then return w > h end
    if o == "portrait" then return w < h end
    return true
end

local function monoSeconds()
    local ok, v = pcall(function() local t = require("ui/time"); return t.to_s(t.now()) end)
    return ok and v or os.time()
end

local PNG_MAGIC = "\137PNG"
local dashboard_open = false   -- true while a dashboard is open

local DashView = InputContainer:extend{
    name = "tokpaper_view",
    covers_fullscreen = true,
    modal = true,
    screens = nil,          -- list of screen names
    refresh_s = 60,         -- server-suggested refresh interval
    idx = 1,
    updates = 0,            -- number of image updates shown (drives the periodic full refresh)
    flip = 0,               -- alternate between two cache files so a stale image is never reused
}

function DashView:init()
    self.is_android = Device:isAndroid()
    dashboard_open = true
    -- Orientation: only the real screen shape matters (§36). Nothing happens when it already matches.
    self.recheck_fn = function() if not self.closed then self:update(false) end end
    self.recheck2_fn = function() if not self.closed then self:update(false) end end
    self.fix_fn = function() if not self.closed then pcall(self.enforceRotation, self, true); self:update(false) end end
    pcall(self.enforceRotation, self, true)
    UIManager:scheduleIn(1.5, self.recheck_fn)
    UIManager:scheduleIn(5, self.recheck2_fn)
    self:setDims()
    if Device:isTouchDevice() then
        self.ges_events = {
            Tap = { GestureRange:new{ ges = "tap", range = function() return self.dimen end } },
            Swipe = { GestureRange:new{ ges = "swipe", range = function() return self.dimen end } },
        }
    end
    if Device:hasKeys() then
        self.key_events = { Close = { { Device.input.group.Back } } }
    end

    -- Timers (kept as fields so close() can unschedule exactly these functions).
    self.tick_fn = function() self:onTick() end
    self.rotate_fn = function() self:onRotateTimer() end
    self.blink_fn = function() self:onBlink() end

    -- Keep awake: tell UIManager not to standby, and tell AutoSuspend (via the
    -- shared flag it checks before suspending) to hold off. Both restored in onCloseWidget.
    UIManager:preventStandby()
    self.standby_prevented = true
    self.prev_pause = PluginShare.pause_auto_suspend
    PluginShare.pause_auto_suspend = true

    self:update(true)
    self:startTimers()
end

function DashView:setDims()
    self.w, self.h = Screen:getWidth(), Screen:getHeight()
    self.dimen = Geom:new{ x = 0, y = 0, w = self.w, h = self.h }
end

-- Seconds between re-fetches. E-ink is slow and ghosts, so never faster than 60 s there.
function DashView:interval()
    local s = tonumber(self.refresh_s) or 60
    if not self.is_android then s = math.max(s, 60) end
    return math.max(s, 10)
end

function DashView:startTimers()
    self:stopTimers()
    UIManager:scheduleIn(self:interval(), self.tick_fn)
    local r = getRotate()
    if r > 0 then UIManager:scheduleIn(r, self.rotate_fn) end
end

function DashView:stopTimers()
    UIManager:unschedule(self.tick_fn)
    UIManager:unschedule(self.rotate_fn)
end

-- Fetch the current screen and swap it in. `force_full` requests a full e-ink refresh.
-- On any failure the previous image stays on screen and a small notice is shown.
-- If a fixed orientation is configured and something rotated the screen away from it,
-- rotate back. At most once per 2 s so two rotators can never fight in a loop.
function DashView:enforceRotation(no_guard)
    if self.closed then return end
    if shapeOk() then self.rot_tries = 0; self.rot_gave_up = nil; return end
    if self.rot_gave_up then return end
    local now = monoSeconds()
    if not no_guard and self.last_forced and now - self.last_forced < 2 then return end
    self.last_forced = now
    if (self.rot_tries or 0) >= 2 then
        self.rot_gave_up = true
        logger.info("TokPaper: rotation gave up")
        return
    end
    if self.saved_rotation == nil then
        self.saved_rotation = Screen:getRotationMode()
        -- Ignore the accelerometer while open, or KOReader may rotate us back; restored on close.
        self.prev_ignore_gsensor = G_reader_settings:readSetting("input_ignore_gsensor")
        G_reader_settings:saveSetting("input_ignore_gsensor", true)   -- in memory only, not flushed
        pcall(function() Device:toggleGSensor(false) end)
        self.gsensor_changed = true
    end
    local cur = Screen:getRotationMode()
    if not self.rot_tries or self.rot_tries == 0 then self.rot_base = cur end
    local base = tonumber(self.rot_base) or tonumber(cur) or 0
    local cand = (self.rot_tries or 0) == 0 and (base + 3) % 4 or (base + 1) % 4
    self.rot_tries = (self.rot_tries or 0) + 1
    setRotation(cand)
    -- Android applies rotation asynchronously: re-check the shape shortly.
    UIManager:unschedule(self.fix_fn)
    UIManager:scheduleIn(1.5, self.fix_fn)
end

function DashView:update(force_full)
    if self.closed then return end
    pcall(self.enforceRotation, self)
    pcall(logRotation)
    -- Rotation: if the screen size changed, adopt it (the new fetch below is sized to it).
    if Screen:getWidth() ~= self.w or Screen:getHeight() ~= self.h then
        self:setDims()
        force_full = true
    end
    local ok, err = pcall(function() return self:fetchAndShow(force_full) end)
    if not ok then
        logger.warn("TokPaper: update failed:", err)
        notify(_("TokPaper: display error"))
    end
end

function DashView:fetchAndShow(force_full)
    local name = self.screens[self.idx]
    local url = string.format("%s/screen/%s.png?w=%d&h=%d&theme=%s&shift=auto%s",
        getUrl(), name, self.w, self.h, effectiveTheme(), batteryQuery())
    local body, err, status = httpGet(url)
    if not body and (status == 400 or status == 404) and not self.refetching then
        -- Screen no longer offered: adopt the server's current list and move on.
        self.refetching = true
        local adopted = false
        pcall(function()
            local b = httpGet(getUrl() .. "/api/screens.json")
            local data = b and jsonDecode(b)
            local names = {}
            for _i, n in ipairs(type(data) == "table" and data.screens or {}) do
                if type(n) == "string" then names[#names + 1] = n end
            end
            if #names > 0 then
                self.screens = names
                self.idx = math.min(math.max(self.idx, 1), #names)
                adopted = true
            end
        end)
        if adopted then
            local ok2, e2 = pcall(function() return self:fetchAndShow(force_full) end)
            self.refetching = false
            if not ok2 then logger.warn("TokPaper: refetch failed:", e2) end
            return
        end
        self.refetching = false
    end
    if not body then
        notify(_("TokPaper: ") .. tostring(err))
        return
    end
    if body:sub(1, 4) ~= PNG_MAGIC then
        notify(_("TokPaper: server did not return a PNG"))
        return
    end

    self.flip = 1 - self.flip
    local path = string.format("%s/cache/tokpaper_%d.png", DataStorage:getDataDir(), self.flip)
    local f = io.open(path, "wb")
    if not f then notify(_("TokPaper: cannot write cache file")); return end
    f:write(body); f:close()

    self.img_w = self.w      -- the server renders exactly screen size, so native width == self.w
    local img = ImageWidget:new{
        file = path, file_do_cache = false,
        width = self.w, height = self.h, scale_factor = 0,   -- best fit, keep aspect
    }
    local old = self.img
    self.img = img
    self[1] = FrameContainer:new{
        background = Blitbuffer.COLOR_WHITE, bordersize = 0, padding = 0, margin = 0,
        CenterContainer:new{ dimen = Geom:new{ w = self.w, h = self.h }, img },
    }
    if old then pcall(function() old:free() end) end

    -- Refresh mode: Android always fast; e-ink partial "ui", with a full refresh every N updates.
    self.updates = self.updates + 1
    local mode
    if self.is_android then
        mode = "fast"
    elseif force_full or self.updates % math.max(1, getFullEvery()) == 0 then
        mode = "full"
    else
        mode = "ui"
    end
    UIManager:setDirty(self, mode)

    self:setupBlink(name, path)
    self:fetchHits(name)
end

-- Home screen only: fetch the tap boxes (same w/h/theme/shift as the image). Failure is harmless:
-- with no boxes, taps simply flip pages.
function DashView:fetchHits(name)
    self.hits = nil
    if name ~= "home" then return end
    pcall(function()
        local body = httpGet(string.format("%s/api/home/hits.json?w=%d&h=%d&theme=%s&shift=auto",
            getUrl(), self.w, self.h, effectiveTheme()))
        local list = body and jsonDecode(body)
        if type(list) ~= "table" then return end
        local hits = {}
        for _i, e in ipairs(list) do
            local b = type(e) == "table" and e.box
            if type(e.entity_id) == "string" and type(b) == "table" and #b >= 4 then
                hits[#hits + 1] = { id = e.entity_id, x0 = b[1], y0 = b[2], x1 = b[3], y1 = b[4],
                    confirm = e.confirm == true, name = tostring(e.name or e.entity_id), action = e.action }
            end
        end
        self.hits = hits
    end)
end

-- Convert a tap (screen pixels) to image pixels, accounting for the offset/scale the image is
-- drawn with (normally 1:1 at 0,0 because the server renders exactly screen size), and return
-- the entity_id of the box under it, if any.
function DashView:hitAt(x, y)
    if not self.hits or #self.hits == 0 then return nil end
    local ix, iy = x, y
    local ox, oy, scale = 0, 0, 1
    pcall(function()
        local sz = self.img:getSize()
        if sz and sz.w > 0 and sz.h > 0 then
            ox, oy = (self.w - sz.w) / 2, (self.h - sz.h) / 2
            scale = sz.w / (self.img_w or sz.w)             -- drawn width / native width
            ix, iy = (x - ox) / scale, (y - oy) / scale
        end
    end)
    for _i, h in ipairs(self.hits) do
        if ix >= h.x0 and ix < h.x1 and iy >= h.y0 and iy < h.y1 then
            -- also return the box in screen pixels (for visual feedback)
            local rect = Geom:new{ x = math.floor(h.x0 * scale + ox), y = math.floor(h.y0 * scale + oy),
                                   w = math.floor((h.x1 - h.x0) * scale), h = math.floor((h.y1 - h.y0) * scale) }
            return h.id, rect, h
        end
    end
    return nil
end

-- Monotonic-ish seconds, used to ignore taps right after a toggle.
local function nowSeconds()
    local ok, v = pcall(function() local t = require("ui/time"); return t.to_s(t.now()) end)
    return ok and v or os.time()
end

-- "Ask first" entities: confirm before anything happens (no inversion / lockout until OK).
function DashView:askConfirm(entity_id, name, action, rect)
    local on = action ~= "turn_off" and action == "turn_on"
    local text, ok_text
    if action == "turn_off" then text, ok_text = string.format(_("Turn OFF %s?"), name), _("Turn off")
    elseif on then text, ok_text = string.format(_("Turn ON %s?"), name), _("Turn on")
    else text, ok_text = string.format(_("Toggle %s?"), name), _("Toggle") end
    pcall(function()
        UIManager:show(ConfirmBox:new{
            text = text, ok_text = ok_text, cancel_text = _("Cancel"),
            ok_callback = function() self:toggleEntity(entity_id, rect, true) end,
        })
    end)
end

function DashView:toggleEntity(entity_id, rect, confirmed)
    self.toggle_until = nowSeconds() + 2     -- ignore further Home taps for 2 s (a repeat tap would flip it back)
    -- Immediate feedback: invert the tapped row in the screen buffer and refresh just that region
    -- ("fast"), so the tap visibly registers while the (slow) request runs.
    pcall(function()
        if rect then
            Screen.bb:invertRect(rect.x, rect.y, rect.w, rect.h)
            UIManager:setDirty(nil, "fast", rect)
        end
    end)
    -- Run the request on the next UI tick so the inverted row is painted first.
    UIManager:scheduleIn(0.15, function() self:doToggle(entity_id, confirmed) end)
end

function DashView:doToggle(entity_id, confirmed)
    if self.closed then return end
    local ok, err = pcall(function()
        local payload = { entity_id = entity_id }
        if confirmed then payload.confirm = true end
        local code, body = httpPostJson(getUrl() .. "/api/home/toggle", jsonEncode(payload))
        if code == 200 or code == 409 then      -- 409: already being handled; just show the current state
            self:update(false)                     -- show the new state at once, stay on Home
        elseif code == 428 then
            -- Server says this entity needs confirmation (hits were older): ask now, using its name.
            self.toggle_until = nil
            self:update(false)
            local info = select(2, pcall(jsonDecode, body or "")) or {}
            local name = type(info) == "table" and info.name or entity_id
            self:askConfirm(entity_id, tostring(name), nil, nil)
        elseif code == 403 then
            self:update(false)                     -- repaint to drop the feedback inversion
            local info = select(2, pcall(jsonDecode, body or ""))
            if type(info) == "table" and info.readonly then briefMessage(_("Display only"))
            else briefMessage(_("Control is off — enable it in setup")) end
        else
            self:update(false)
            if code == 429 then briefMessage(_("Too fast — try again"))
            elseif code == 502 then briefMessage(_("Home Assistant did not respond"))
            elseif code == nil then briefMessage(_("TokPaper: server unreachable"))
            else briefMessage(string.format(_("Toggle refused (HTTP %d)"), code)) end
        end
    end)
    if not ok then logger.warn("TokPaper: toggle failed:", err); briefMessage(_("TokPaper: toggle failed")) end
end

-- ---------------------------------------------------------------------------
-- Clock colon blink (Android only; e-ink must never do this)
--
-- After the clock PNG is shown we ask the server where the colon is
-- (/api/clock.json -> colon_box + bg). Every 0.5 s we then alternately paint
-- that small box with the background colour straight into the screen buffer and
-- restore it from the decoded image, refreshing only that rectangle ("fast").
-- Any failure simply disables the blink; the picture itself is unaffected.
-- ---------------------------------------------------------------------------
local BLINK_PERIOD = 0.5

function DashView:stopBlink()
    UIManager:unschedule(self.blink_fn)
    self.blink = nil
    if self.blink_bb then pcall(function() self.blink_bb:free() end); self.blink_bb = nil end
end

function DashView:setupBlink(name, path)
    self:stopBlink()
    if not (self.is_android and name == "clock") then return end
    local ok, err = pcall(function()
        -- Same w/h/theme/shift as the image request (the server derives "auto" shift from the minute).
        local body = httpGet(string.format("%s/api/clock.json?w=%d&h=%d&theme=%s&shift=auto",
            getUrl(), self.w, self.h, effectiveTheme()))
        if not body then return end
        local info = jsonDecode(body)
        local box = info and info.colon_box
        local r, g, b = tostring(info and info.bg or ""):match("^#(%x%x)(%x%x)(%x%x)$")
        if type(box) ~= "table" or not r then return end
        local x0, y0, x1, y1 = tonumber(box[1]), tonumber(box[2]), tonumber(box[3]), tonumber(box[4])
        if not (x0 and y0 and x1 and y1 and x1 > x0 and y1 > y0) then return end
        -- Decode the shown PNG once so the colon can be restored from it later.
        local bb = require("ui/renderimage"):renderImageFile(path, false)
        if not bb then return end
        if bb:getWidth() ~= self.w or bb:getHeight() ~= self.h then   -- image must map 1:1 onto the screen
            bb:free()
            return
        end
        self.blink_bb = bb
        self.blink = {
            x = math.floor(x0), y = math.floor(y0), w = math.floor(x1 - x0), h = math.floor(y1 - y0),
            color = Blitbuffer.ColorRGB32(tonumber(r, 16), tonumber(g, 16), tonumber(b, 16), 0xFF),
            hidden = false,
        }
        UIManager:scheduleIn(BLINK_PERIOD, self.blink_fn)
    end)
    if not ok then
        logger.warn("TokPaper: blink disabled:", err)
        self:stopBlink()
    end
end

-- Draw the blink box into `bb` in its current state (colon hidden = filled with bg).
function DashView:paintBlink(bb, restore)
    local k = self.blink
    if restore then
        bb:blitFrom(self.blink_bb, k.x, k.y, k.x, k.y, k.w, k.h)
    else
        bb:paintRectRGB32(k.x, k.y, k.w, k.h, k.color)
    end
end

function DashView:onBlink()
    if self.closed or self.suspended or not self.blink then return end
    local ok, err = pcall(function()
        -- Only draw while we are the visible top widget (a toast or dialog above us must not be painted over).
        local top = true
        if type(UIManager.getTopmostVisibleWidget) == "function" then
            top = (UIManager:getTopmostVisibleWidget() == self)
        end
        if top then
            local k = self.blink
            k.hidden = not k.hidden
            self:paintBlink(Screen.bb, not k.hidden)
            UIManager:setDirty(nil, "fast", Geom:new{ x = k.x, y = k.y, w = k.w, h = k.h })
        end
        UIManager:scheduleIn(BLINK_PERIOD, self.blink_fn)
    end)
    if not ok then
        logger.warn("TokPaper: blink stopped:", err)
        self:stopBlink()
    end
end

-- A full repaint redraws the image (colon visible); re-apply the "hidden" phase on top of it.
function DashView:paintTo(bb, x, y)
    InputContainer.paintTo(self, bb, x, y)
    if self.blink and self.blink.hidden then
        local ok = pcall(self.paintBlink, self, bb, false)
        if not ok then self:stopBlink() end
    end
end

function DashView:onTick()
    self:update(false)
    if not self.closed and not self.suspended then
        UIManager:scheduleIn(self:interval(), self.tick_fn)
    end
end

function DashView:onRotateTimer()
    if self.closed or self.suspended then return end
    self:goto_(self.idx % #self.screens + 1)
end

-- Jump to screen number `i` (wraps) and restart the timers so the new screen gets a full period.
function DashView:goto_(i)
    self.idx = (i - 1) % #self.screens + 1
    self:stopTimers()
    self:update(false)
    if not self.closed then self:startTimers() end
end

function DashView:onTap(_arg, ges)
    local x = ges.pos and ges.pos.x or 0
    local y = ges.pos and ges.pos.y or 0
    if self.screens[self.idx] == "home" then
        if self.toggle_until and nowSeconds() < self.toggle_until then return true end   -- debounce
        local id, rect, hit = self:hitAt(x, y)
        if id then
            if hit.confirm then self:askConfirm(id, hit.name, hit.action, rect)
            else self:toggleEntity(id, rect) end
            return true
        end
    end
    if x < self.w / 3 then
        self:goto_(self.idx - 1)
    elseif x > self.w * 2 / 3 then
        self:goto_(self.idx + 1)
    elseif self.screens[self.idx] == "frontdoor" and self:openLive() then
        return true
    else
        self:onClose()
    end
    return true
end

-- Front door, middle tap: open live video (<server>/live) in the system browser where the device has one
-- (Android). The dashboard stays open underneath, so the device's Back button returns here.
function DashView:openLive()
    local ok, can = pcall(function() return Device.canOpenLink and Device:canOpenLink() end)
    if not ok or not can then return false end
    local opened = pcall(function() Device:openLink(getUrl() .. "/live?back=close") end)
    if not opened then
        UIManager:show(Notification:new{ text = _("Could not open the browser") })
    end
    return true
end

function DashView:onSwipe(_arg, ges)
    local d = ges.direction
    if d == "west" then self:goto_(self.idx + 1)       -- swipe left = next
    elseif d == "east" then self:goto_(self.idx - 1)   -- swipe right = previous
    end
    return true
end

-- Rotation / resolution change broadcast by KOReader: re-fetch at the new size.
function DashView:onSetRotationMode()
    -- Someone changed the rotation: re-check (deferred so the change has settled), then re-render.
    UIManager:scheduleIn(0.3, function() if not self.closed then self:update(true) end end)
end

function DashView:onScreenResize()
    self:stopTimers()
    self:update(true)
    if not self.closed then self:startTimers() end
end

function DashView:onSuspend()
    self.suspended = true
    self:stopTimers()
    self:stopBlink()
end

function DashView:onResume()
    self.suspended = false
    -- Network may still be coming back up; a failure here just keeps the old image until the next tick.
    UIManager:scheduleIn(2, function()
        if self.closed or self.suspended then return end
        self:update(true)
        self:startTimers()
    end)
end

function DashView:onClose()
    UIManager:close(self)
    return true
end

-- Always runs when the widget leaves the stack: undo every side effect.
function DashView:onCloseWidget()
    self.closed = true
    self:stopTimers()
    self:stopBlink()
    for _, f in ipairs{ "recheck_fn", "recheck2_fn", "fix_fn" } do
        if self[f] then pcall(function() UIManager:unschedule(self[f]) end) end
    end
    if self.standby_prevented then
        self.standby_prevented = false
        UIManager:allowStandby()
        PluginShare.pause_auto_suspend = self.prev_pause
    end
    if self.img then pcall(function() self.img:free() end); self.img = nil end
    if self.gsensor_changed then
        self.gsensor_changed = false
        pcall(function()
            if self.prev_ignore_gsensor == nil then G_reader_settings:delSetting("input_ignore_gsensor")
            else G_reader_settings:saveSetting("input_ignore_gsensor", self.prev_ignore_gsensor) end
            if self.prev_ignore_gsensor ~= true then Device:toggleGSensor(true) end
        end)
    end
    if self.saved_rotation ~= nil then self.last_forced = nil; setRotation(self.saved_rotation) end
    dashboard_open = false
    UIManager:setDirty(nil, "full")
end

-- ---------------------------------------------------------------------------
-- The plugin (menu + launcher)
-- ---------------------------------------------------------------------------
local TokPaper = WidgetContainer:extend{
    name = "tokpaper",
    is_doc_only = false,
}

local autostart_done = false   -- autostart fires once per KOReader launch

function TokPaper:init()
    self.ui.menu:registerToMainMenu(self)
    -- Optional autostart: open the dashboard shortly after KOReader starts (file manager only,
    -- never over an open book).
    if not autostart_done and not self.ui.document and G_reader_settings:isTrue(KEY_AUTOSTART)
       and getUrl() ~= "" then
        autostart_done = true
        UIManager:scheduleIn(3, function()
            if not dashboard_open then self:start() end
        end)
    end
end

-- Save `url` and persist it to disk right away.
local function saveUrl(url)
    G_reader_settings:saveSetting(KEY_URL, url)
    G_reader_settings:flush()
end

-- Server address dialog. On Save the address is probed (GET /health) first; if nothing
-- answers "ok" the old address is kept unless the user chooses "Save anyway".
function TokPaper:askServerAddress(then_start, text)
    local dialog
    dialog = InputDialog:new{
        title = _("TokPaper server address"),
        input = text or getUrl(),
        input_hint = "http://192.0.2.10:8090",
        buttons = {{
            { text = _("Cancel"), callback = function() UIManager:close(dialog) end },
            { text = _("Save"), is_enter_default = true, callback = function()
                local typed = dialog:getInputText()
                local url = normalizeUrl(typed)
                UIManager:close(dialog)
                if url == "" then saveUrl(""); return end
                local finish = function()
                    saveUrl(url)
                    if then_start then self:start() end
                end
                local body = httpGet(url .. "/health")
                if body and body:match("^%s*ok%s*$") then return finish() end
                UIManager:show(ConfirmBox:new{
                    text = string.format(_("No TokPaper server answered at %s"), url),
                    ok_text = _("Save anyway"),
                    ok_callback = finish,
                    cancel_text = _("Edit"),
                    cancel_callback = function() self:askServerAddress(then_start, typed) end,
                })
            end },
        }},
    }
    UIManager:show(dialog)
    dialog:onShowKeyboard()
end

-- ---------------------------------------------------------------------------
-- Auto-discovery: broadcast a UDP probe, servers answer with a small JSON blob.
-- The server's address is the datagram's sender IP (never trusted from the JSON).
-- ---------------------------------------------------------------------------
local DISCOVERY_PROBE = "TOKPAPER_DISCOVER v1"
local DISCOVERY_PORT = 48090

-- Returns a list of { name=, host=, port=, url= } (deduped by url). Blocks ~2 s. Never raises.
local function discoverServers()
    local found, seen = {}, {}
    local udp
    pcall(function()
        local socket = require("socket")
        udp = (socket.udp4 or socket.udp)()
        udp:setsockname("0.0.0.0", 0)
        udp:setoption("broadcast", true)
        udp:settimeout(0.2)
        for _try = 1, 3 do
            udp:sendto(DISCOVERY_PROBE, "255.255.255.255", DISCOVERY_PORT)
            local deadline = socket.gettime() + 0.65
            while socket.gettime() < deadline do
                local data, ip = udp:receivefrom()      -- returns nil, "timeout" when nothing arrived
                if data and ip then
                    local ok, info = pcall(jsonDecode, data)
                    local port = ok and type(info) == "table" and info.tokpaper and tonumber(info.port)
                    if port then
                        local url = string.format("http://%s:%d", ip, port)
                        if not seen[url] then
                            seen[url] = true
                            found[#found + 1] = { name = tostring(info.name or ip), host = ip, port = port, url = url }
                        end
                    end
                end
            end
        end
    end)
    if udp then pcall(function() udp:close() end) end
    return found
end

-- Verify the chosen server answers /health, then save it (and start if asked).
function TokPaper:useDiscovered(entry, then_start)
    local body = httpGet(entry.url .. "/health")
    if not (body and body:match("^%s*ok%s*$")) then
        notify(_("TokPaper: server did not answer /health"))
        return self:askServerAddress(then_start)
    end
    saveUrl(entry.url)
    if then_start then self:start() end
end

-- Search the LAN, then let the user confirm / pick. Falls back to the manual dialog.
function TokPaper:discover(then_start)
    local msg = InfoMessage:new{ text = _("Searching for TokPaper…") }
    UIManager:show(msg)
    -- Give the message a chance to paint before the ~2 s blocking search.
    UIManager:scheduleIn(0.3, function()
        local ok, list = pcall(discoverServers)
        UIManager:close(msg)
        if not ok then list = {} end
        if #list == 0 then
            UIManager:show(InfoMessage:new{
                text = _("No TokPaper server answered — is it running on this Wi-Fi?"),
                timeout = 4,
                dismiss_callback = function() self:askServerAddress(then_start) end,
            })
        elseif #list == 1 then
            local e = list[1]
            UIManager:show(ConfirmBox:new{
                text = string.format(_("Found TokPaper on %s (%s:%d). Use it?"), e.name, e.host, e.port),
                ok_text = _("Use it"),
                ok_callback = function() self:useDiscovered(e, then_start) end,
                cancel_callback = function() self:askServerAddress(then_start) end,
            })
        else
            local dialog
            local rows = {}
            for _i, e in ipairs(list) do
                rows[#rows + 1] = {{
                    text = string.format("%s (%s:%d)", e.name, e.host, e.port),
                    callback = function() UIManager:close(dialog); self:useDiscovered(e, then_start) end,
                }}
            end
            rows[#rows + 1] = {{ text = _("Cancel"), callback = function() UIManager:close(dialog) end }}
            dialog = ButtonDialog:new{ title = _("Several TokPaper servers found"), buttons = rows }
            UIManager:show(dialog)
        end
    end)
end

function TokPaper:start()
    if getUrl() == "" then return self:discover(true) end
    local ok, err = pcall(function()
        local body, e = httpGet(getUrl() .. "/api/screens.json")
        if not body then notify(_("TokPaper: ") .. tostring(e)); return end
        local data = jsonDecode(body)
        local names = {}
        for _i, n in ipairs(type(data) == "table" and data.screens or {}) do
            if type(n) == "string" then names[#names + 1] = n end
        end
        if #names == 0 then notify(_("TokPaper: server has no screens")); return end
        UIManager:show(DashView:new{ screens = names, refresh_s = tonumber(data.refresh_s) or 60 })
    end)
    if not ok then
        logger.warn("TokPaper: start failed:", err)
        notify(_("TokPaper: could not start"))
    end
end

-- A radio-style menu entry that stores `value` under `key`.
local function radio(text, key, value, default)
    return {
        text = text,
        keep_menu_open = true,
        checked_func = function()
            local cur = G_reader_settings:readSetting(key)
            if cur == nil then cur = default end
            return tonumber(cur) == tonumber(value) or cur == value
        end,
        callback = function() G_reader_settings:saveSetting(key, value); G_reader_settings:flush() end,
    }
end

function TokPaper:addToMainMenu(menu_items)
    local theme_items, rotate_items, full_items = {}, {}, {}
    for _i, t in ipairs(THEMES) do theme_items[#theme_items + 1] = radio(t, KEY_THEME, t, "auto") end
    for _i, c in ipairs(ROTATE_CHOICES) do rotate_items[#rotate_items + 1] = radio(c[2], KEY_ROTATE, c[1], 0) end
    local orient_items = {}
    for _i, c in ipairs(ORIENT_CHOICES) do orient_items[#orient_items + 1] = radio(c[2], KEY_ORIENT, c[1], "auto") end
    for _i, n in ipairs(FULL_CHOICES) do
        full_items[#full_items + 1] = radio(tostring(n), KEY_FULL, n, 10)
    end
    menu_items.tokpaper = {
        text = _("TokPaper"),
        sorting_hint = "tools",
        sub_item_table = {
            { text = _("Start dashboard"), callback = function() self:start() end },
            { text = _("Find server automatically"), callback = function() self:discover(false) end },
            { text = _("Server address…"), keep_menu_open = true, callback = function() self:askServerAddress(false) end },
            { text = _("Theme"), sub_item_table = theme_items },
            { text = _("Auto-rotate"), sub_item_table = rotate_items },
            { text = _("Orientation"), sub_item_table = orient_items },
            { text = _("Full e-ink refresh every N updates"), sub_item_table = full_items },
            {
                text = _("Start automatically when KOReader opens"),
                keep_menu_open = true,
                checked_func = function() return G_reader_settings:isTrue(KEY_AUTOSTART) end,
                callback = function() G_reader_settings:toggle(KEY_AUTOSTART); G_reader_settings:flush() end,
            },
        },
    }
end

return TokPaper
