-- Dump PoB's English gem tooltip stat lines (as GemTooltip.lua builds them) for D02.
-- Run from the PoB src directory with the upstream runtime on LUA_PATH: luajit pob_gem_lines.lua <output.json>
local output = assert(arg[1])
io.read = function() error('unexpected interactive startup prompt') end
dofile('HeadlessWrapper.lua')
assert(build and not __mainObject__.promptMsg, 'engine startup failed')
local dkjson = require('dkjson')

-- Upstream breaks a description at every line break; our PoB keeps it whole in the gem tooltips
-- (StatDescriber's `whole`), so its lines are read the same way here.
local file = assert(io.open('Modules/StatDescriber.lua'))
local source, changed = file:read('*a'):gsub('statDesc:gsub%("\\\\n", "\\n"%):gmatch%("%[%^\\n%]%+"%)',
    function() return 'statDesc:gsub("\\\\n", "\\1"):gmatch("[^\\1]+")' end)
file:close()
assert(changed == 1, 'StatDescriber.lua no longer splits descriptions the way this expects')
data.describeStats = assert(loadstring(source, '@Modules/StatDescriber.lua'))()

-- Upstream names a few scopes with a capital ("Skewer") while the file is lower case; Windows does
-- not mind, Linux does. Try the scope as written, then lower case.
local function describe(stats, scope, ...)
    local ok, lines = pcall(data.describeStats, stats, scope, ...)
    if ok then return lines end
    return data.describeStats(stats, scope:lower(), ...)
end

local function statLines(grantedEffect, statSet, level)
    local instance = { quality = 0, level = level }
    local stats = calcLib.buildSkillInstanceStats(instance, grantedEffect, statSet)
    local lines = describe(stats, statSet.statDescriptionScope)
    local out = { }
    for i, line in ipairs(lines) do out[i] = line end
    return out
end

local function qualityLines(grantedEffect)
    local out = { }
    for _, stat in ipairs(grantedEffect.qualityStats or { }) do
        local statSet = grantedEffect.statSets[(stat[3] and stat[3][1] or 0) + 1] or grantedEffect.statSets[1]
        for _, line in ipairs(describe({ [stat[1]] = 20 * stat[2] }, statSet.statDescriptionScope, true)) do
            out[#out + 1] = line
        end
    end
    return out
end

local function effect(grantedEffect)
    local levels = { }
    for level in pairs(grantedEffect.levels) do levels[#levels + 1] = level end
    table.sort(levels)
    -- lowest level, level 20 (the usual uncut maximum, used by the value check) and the highest level
    local picked = { levels[1] }
    if grantedEffect.levels[20] and levels[1] ~= 20 then picked[#picked + 1] = 20 end
    if levels[#levels] ~= picked[#picked] then picked[#picked + 1] = levels[#levels] end
    local sets = { }
    for index, statSet in ipairs(grantedEffect.statSets or { }) do
        local byLevel = { }
        for _, level in ipairs(picked) do byLevel[tostring(level)] = statLines(grantedEffect, statSet, level) end
        sets[index] = { label = statSet.label, lines = byLevel }
    end
    return { id = grantedEffect.id, name = grantedEffect.name, description = grantedEffect.description,
             support = grantedEffect.support or false, castTime = grantedEffect.castTime,
             statSets = sets, quality = qualityLines(grantedEffect) }
end

local gems = { }
for gemId, gem in pairs(data.gems) do
    local effects = { effect(gem.grantedEffect) }
    for _, extra in ipairs(gem.additionalGrantedEffects or { }) do effects[#effects + 1] = effect(extra) end
    local tags = { }
    for tag in pairs(gem.tags or { }) do tags[#tags + 1] = tag end
    table.sort(tags)
    gems[gemId] = { name = gem.name, gameId = gem.gameId, tagString = gem.tagString, tags = tags, effects = effects }
end
local file = assert(io.open(output, 'w'))
file:write(dkjson.encode(gems, { keyorder = { } }))
file:close()
print('gem lines: ' .. output)
