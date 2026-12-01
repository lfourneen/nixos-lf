{ pkgs, ...}:

{
  services.pulseaudio.enable = false; # Use Pipewire, the modern sound subsystem

  security.rtkit.enable = true; # Enable RealtimeKit for audio purposes

  services.pipewire = {
    enable = true;
    alsa.enable = true;
    alsa.support32Bit = true;
    pulse.enable = true;
  };

  environment.systemPackages = with pkgs; [
    # JACK clients start through the `pw-jack` wrapper instead of a global LD_LIBRARY_PATH.
    pipewire.jack
    pwvucontrol
  ];
}
