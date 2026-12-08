{ lib }:

let
  maximizedApps = [ "code" ''^dev\.zed\.Zed$'' "firefox$" "obsidian$" ];

  floatingApps = [
    ''^org\.gnome\.(Console|Loupe|Calendar|calendar|Calculator|Nautilus|TextEditor)$''
    ''^(systemsettings|org\.kde\.(dolphin|konsole|systemsettings|discover|spectacle|gwenview|okular|ark|kate|kwrite|kinfocenter|plasma-systemmonitor|kwalletmanager|khelpcenter|kmenuedit|kfontview|kcolorschemeeditor|kcalc|kdeconnect\.app|filelight|partitionmanager|ksystemlog|skanpage|kamoso|plasma\.emojier|qrca|bluedevilwizard|knetattach|PrintQueue|ConfigurePrinter|drkonqi|drkonqi\.coredump\.gui))$''
    "zenity"
    ''org\.kde\.polkit-kde-authentication-agent-1''
    "nm-connection-editor"
    "blueman-manager"
    "pavucontrol"
    "^steam$"
    "^steam_proton$"
    "^electron$"
    "^imv$"
    "^bilibili$"
    "^QQ$"
    "^wechat$"
    "^Weixin$"
    "^[cC]om.alibabainc.dingtalk$"
    "^com-st-microxplorer-maingui-STM32CubeMX$"
    "^org.prismlauncher.PrismLauncher$"
    "^net.lutris.Lutris$"
    "^steam_app_default$"
    "^null$"
  ];

  floatingTitles = [
    "Dialog|Properties|Preferences|Settings|Rename|Authentication"
    "[Ww][Ee][Cc][Hh][Aa][Tt]|[Ww][Ee][Ii][Xx][Ii][Nn]|微信"
    "^Official Accounts$|^Service Accounts$"
    "钉钉|保存"
    "STM32CubeMX Untitled"
  ];

  floatingDialogs = [
    { app_id = ''org\.keepassxc\.KeePassXC''; title = "Auto-Type"; }
    { app_id = "Bitwarden"; title = "unlock"; }
  ];

  # Browser tab titles can contain "Open" or "File". Only match the whole dialog title.
  fileDialogTitle = "^(Open|Save|Select)( a)?( File| Folder| Files| As)?$";
  fileChooserApps = [ ''org\.gtk\.FileChooserDialog'' ''^dev\.noctalia\.luciole-chooser$'' ];

  # Umbriel uses ECMAScript regexes. Match ASCII dialog names case-insensitively.
  ignoreCase = word:
    lib.concatMapStrings (c: "[${c}${lib.toUpper c}]") (lib.stringToCharacters word);
  onlyOfficeDialogs = lib.concatMapStringsSep "|" ignoreCase [ "dialog" "settings" "preferences" "about" ];
  fileDialog = {
    default_floating = true;
    # Umbriel accepts an initial size, while clients retain control of subsequent resizes.
    default_floating_size_px = { width = 800; height = 1000; };
  };
  undecorated = {
    corner_radius = 0;
    blur = false;
    shadow = false;
    border_width = 0;
    outer_border_width = 0;
  };

in
[
  { blur = true; }
  { match.is_focused = false; opacity = 0.9; }
  { match.app_id = maximizedApps; default_maximize = true; }
  {
    match = {
      app_id = "firefox$";
      title = [
        "^Picture-in-Picture$"
        ''^(${ignoreCase "sign"}[ -]?${ignoreCase "in"}\b|${ignoreCase "log"}[ -]?${ignoreCase "in"}\b|登录|登入|登錄)''
      ];
    };
    default_floating = true;
    default_maximize = false;
  }
  {
    match.app_id = "protonvpn-app";
    default_floating = true;
    default_floating_size_px = { width = 400; height = 600; };
  }
  (fileDialog // { match.title = fileDialogTitle; })
  (fileDialog // { match.app_id = fileChooserApps; })
  {
    match.app_id = ''^dev\.noctalia\.luciole$'';
    default_floating = true;
    default_maximize = false;
    default_floating_size_px = { width = 800; height = 600; };
  }
  { match.app_id = floatingApps; default_floating = true; }
  { match.title = floatingTitles; default_floating = true; }
] ++ map (match: { inherit match; default_floating = true; }) floatingDialogs ++ [
  (undecorated // {
    match = {
      app_id = ''^(${ignoreCase "org"}\.${ignoreCase "onlyoffice"}\.${ignoreCase "desktopeditors"}|${ignoreCase "onlyoffice"}.*)$'';
      title = "^(?!.*(${onlyOfficeDialogs})).*$";
    };
    default_maximize = true;
  })
  { match.app_id = "^dsh-desktop"; default_maximize = true; blur = false; }
  (undecorated // {
    match = { app_id = "^catwhale-pet$"; title = "^Catwhale Pet$"; };
    default_floating = true;
    default_focused = false;
    default_position = { anchor = "bottom_right"; x = 24; y = 24; };
  })
]
