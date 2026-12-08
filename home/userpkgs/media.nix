{ pkgs, ... }:

{
  home.packages = with pkgs; [
    gjs
    imv
    mangohud
    mpv
    pkgs.unstable.epic-games-launcher
    scrcpy
  ] ++ pkgs.lib.optional (pkgs ? bilibili) pkgs.bilibili;
}
