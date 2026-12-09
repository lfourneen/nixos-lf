{ pkgs, ... }:

{
  home.packages = with pkgs; [
    gjs
    mangohud
    pkgs.unstable.epic-games-launcher
    scrcpy
  ] ++ pkgs.lib.optional (pkgs ? bilibili) pkgs.bilibili;
}
