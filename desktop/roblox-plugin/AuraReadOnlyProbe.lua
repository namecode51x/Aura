--!strict
-- Aura's read-only Roblox Studio feasibility probe.
-- It accesses exactly one user-selected script and never makes network calls.

local Selection = game:GetService("Selection")
local ScriptEditorService = game:GetService("ScriptEditorService")

local MAX_DISPLAY_CHARS = 20000

local toolbar = plugin:CreateToolbar("Aura")
local openButton = toolbar:CreateButton(
	"AuraReadOnlyProbe",
	"Inspect one selected script (read only)",
	""
)

local widgetInfo = DockWidgetPluginGuiInfo.new(
	Enum.InitialDockState.Float,
	false,
	false,
	640,
	520,
	420,
	340
)

local widget = plugin:CreateDockWidgetPluginGuiAsync(
	"AuraReadOnlyProbe",
	widgetInfo
)
widget.Title = "Aura - Roblox Studio read-only probe"

local frame = Instance.new("Frame")
frame.Name = "Root"
frame.Size = UDim2.fromScale(1, 1)
frame.BackgroundColor3 = Color3.fromRGB(9, 15, 24)
frame.BorderSizePixel = 0
frame.Parent = widget

local status = Instance.new("TextLabel")
status.Name = "Status"
status.Position = UDim2.fromOffset(14, 12)
status.Size = UDim2.new(1, -28, 0, 42)
status.BackgroundTransparency = 1
status.Font = Enum.Font.GothamMedium
status.Text = "Select exactly one Script, LocalScript, or ModuleScript."
status.TextColor3 = Color3.fromRGB(180, 218, 232)
status.TextSize = 13
status.TextWrapped = true
status.TextXAlignment = Enum.TextXAlignment.Left
status.Parent = frame

local inspectButton = Instance.new("TextButton")
inspectButton.Name = "InspectSelection"
inspectButton.Position = UDim2.fromOffset(14, 58)
inspectButton.Size = UDim2.new(1, -28, 0, 36)
inspectButton.BackgroundColor3 = Color3.fromRGB(18, 88, 112)
inspectButton.BorderSizePixel = 0
inspectButton.Font = Enum.Font.GothamSemibold
inspectButton.Text = "INSPECT SELECTED SCRIPT"
inspectButton.TextColor3 = Color3.fromRGB(230, 249, 255)
inspectButton.TextSize = 12
inspectButton.Parent = frame

local sourceBox = Instance.new("TextBox")
sourceBox.Name = "ReadOnlySource"
sourceBox.Position = UDim2.fromOffset(14, 104)
sourceBox.Size = UDim2.new(1, -28, 1, -118)
sourceBox.BackgroundColor3 = Color3.fromRGB(5, 10, 17)
sourceBox.BorderColor3 = Color3.fromRGB(32, 63, 79)
sourceBox.ClearTextOnFocus = false
sourceBox.Font = Enum.Font.Code
sourceBox.MultiLine = true
sourceBox.Text = ""
sourceBox.TextColor3 = Color3.fromRGB(194, 224, 235)
sourceBox.TextSize = 12
sourceBox.TextXAlignment = Enum.TextXAlignment.Left
sourceBox.TextYAlignment = Enum.TextYAlignment.Top
sourceBox.TextEditable = false
sourceBox.Parent = frame

local function inspectSelection()
	local selected = Selection:Get()
	if #selected ~= 1 then
		status.Text = "Select exactly one script. Nothing was read."
		sourceBox.Text = ""
		return
	end

	local instance = selected[1]
	if not instance:IsA("LuaSourceContainer") then
		status.Text = "The selected object is not a script. Nothing was read."
		sourceBox.Text = ""
		return
	end

	local ok, source = pcall(function()
		return ScriptEditorService:GetEditorSource(instance)
	end)
	if not ok or type(source) ~= "string" then
		status.Text = "Studio denied read access to this script."
		sourceBox.Text = ""
		return
	end

	local truncated = #source > MAX_DISPLAY_CHARS
	sourceBox.Text = string.sub(source, 1, MAX_DISPLAY_CHARS)
	status.Text = string.format(
		"Read-only access verified: %s (%d characters)%s",
		instance:GetFullName(),
		#source,
		truncated and " - display truncated" or ""
	)
end

inspectButton.Activated:Connect(inspectSelection)
openButton.Click:Connect(function()
	widget.Enabled = not widget.Enabled
end)
