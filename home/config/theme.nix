{ config, pkgs, ... }:

{
  gtk = {
    enable = true;
    colorScheme = "dark";
    font = {
      name = "Maple Mono NF CN Medium Italic";
      size = 10;
    };

    theme = {
      name = "Adwaita";
      package = pkgs.gnome-themes-extra;
    };

    iconTheme = {
      name = "Adwaita";
      package = pkgs.adwaita-icon-theme;
    };

    gtk3 = {
      enable = true;
      theme = config.gtk.theme;
      extraConfig = {
        gtk-cursor-theme-name = "Iochi Mari (Gym ver.)";
        gtk-cursor-theme-size = 48;
      };
    };

    gtk4 = {
      enable = true;
      # Use GTK 4's built-in Adwaita and its dark preference.
      extraConfig = {
        gtk-cursor-theme-name = "Iochi Mari (Gym ver.)";
        gtk-cursor-theme-size = 48;
      };
    };
  };

  qt = {
    enable = true;

    # Kvantum styles Qt 5 and Qt 6 widgets independently of GTK.
    style.name = "kvantum";
    kvantum = {
      enable = true;
      settings.General.theme = "KvGnomeDark";
    };
  };
}

