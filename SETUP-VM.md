# VM-Setup: GPU-Passthrough für den Flight-Render-Container

Annahme: Proxmox VE als Host, Ubuntu 24.04 LTS Server als VM, RTX 2070 Super per **PCIe-Passthrough (VFIO)**.
Ja: Genau das ist „Passthrough“. Die VM bekommt die physische Karte exklusiv, ein Monitor am DisplayPort/HDMI der Karte
zeigt dann das Bild der VM (nicht das des Hosts). Der Host selbst kann die Karte währenddessen nicht nutzen.

> **Achtung:** Die Proxmox-Installation löscht die Zielplatte komplett. Läuft auf dem Rechner noch Windows, vorher sichern und
> eine eigene SSD für Proxmox nehmen. Solange Proxmox läuft, ist Windows auf diesem Rechner nicht nutzbar.
>
> **Einfachere Alternative:** Ubuntu 24.04 direkt auf eine eigene SSD installieren (ohne Proxmox und Passthrough). Dann entfallen die
> Abschnitte 1 bis 3, ab Abschnitt 4 ist alles gleich.

**Diese Hardware:** i5-9600K (6 Kerne ohne Hyper-Threading, VT-x und VT-d vorhanden), 32 GB RAM, RTX 2070 Super 8 GB.

Der 9600K hat eine iGPU (UHD 630). Der Proxmox-Host nutzt sie für sein Bild (Monitorkabel ans **Mainboard**), die RTX gehört komplett der VM.

> Dieser Teil ist Handarbeit am Host (BIOS, Proxmox) und in der VM. Claude Code übernimmt, sobald Abschnitt 6 grün ist.

## 1. BIOS / UEFI des Hosts

- Virtualisierung an: Intel **VT-x** und **VT-d** (oft unter „System Agent“ bzw. „CPU Configuration“).
- „Above 4G Decoding“ an, „Resizable BAR“ für den Anfang **aus** (macht bei Passthrough oft Ärger).
- iGPU aktivieren („iGPU Multi-Monitor“) und als **primäre Grafik** einstellen („Primary Display: IGFX/CPU Graphics“),
  damit die RTX frei bleibt.

## 2. Proxmox-Host vorbereiten

1. IOMMU im Kernel aktivieren – in `/etc/default/grub` (oder `/etc/kernel/cmdline` bei systemd-boot):
   `intel_iommu=on iommu=pt` (ab Kernel 6.8 ist `intel_iommu=on` laut Proxmox nicht mehr nötig, schadet aber nicht).
   Danach `update-grub` bzw. `proxmox-boot-tool refresh`.
2. VFIO-Module laden – `/etc/modules-load.d/vfio.conf`:
   ```
   vfio
   vfio_iommu_type1
   vfio_pci
   ```
3. Host-Treiber für die Karte blockieren – `/etc/modprobe.d/blacklist-gpu.conf`:
   ```
   blacklist nouveau
   blacklist nvidia
   blacklist nvidiafb
   ```
4. Karte an vfio-pci binden: IDs mit `lspci -nn | grep -i nvidia` holen (2070 Super hat 4 Funktionen:
   VGA, Audio, USB, USB-C/Serial), dann `/etc/modprobe.d/vfio.conf`:
   ```
   options vfio-pci ids=10de:xxxx,10de:yyyy,10de:zzzz,10de:wwww disable_vga=1
   ```
5. `update-initramfs -u -k all`, Reboot.
6. Prüfen: `dmesg | grep -e DMAR -e IOMMU` zeigt IOMMU aktiv; `lspci -nnk -d 10de:` zeigt `Kernel driver in use: vfio-pci`.
   IOMMU-Gruppen prüfen (die GPU-Funktionen sollten allein in ihrer Gruppe sein):
   `for d in /sys/kernel/iommu_groups/*/devices/*; do echo "$(basename $(dirname $(dirname $d))) $(lspci -nns ${d##*/})"; done | sort -n`

## 3. VM anlegen (Proxmox-UI)

- Machine: **q35**, BIOS: **OVMF (UEFI)** + EFI-Disk, CPU-Typ: **host**.
- RAM: **24 GB (24576 MB)**, **Ballooning aus**. Bei Passthrough ist der RAM der VM fest belegt, 8 GB bleiben für Proxmox.
  Nicht mehr vergeben, 32 GB gibt es insgesamt. Bei ZFS als Dateisystem braucht der Host zusätzlich Cache: dann 20 GB oder ext4/LVM nehmen.
- Kerne: **1 Socket, 5 Cores**. Ein Kern bleibt für den Host.
- Disk: 80–100 GB (Blender, Docker-Images, Frames).
- EFI-Disk: „Pre-Enroll keys“ **abwählen** (Secure Boot aus), sonst kann das Laden des NVIDIA-Treibers scheitern.
- Hardware → PCI Device hinzufügen: die RTX auswählen, **All Functions**, **Primary GPU** (wenn der Monitor an der Karte das
  VM-Bild zeigen soll), **PCI-Express** an, ROM-Bar an.
- Ubuntu 24.04 Server installieren (Desktop nur, falls am Monitor eine GUI gewünscht ist – für den Container nicht nötig).

## 4. In der VM: NVIDIA-Treiber

```bash
sudo apt update && sudo apt install -y ubuntu-drivers-common
sudo ubuntu-drivers install          # installiert den empfohlenen Treiber; die RTX 2070 Super (Turing) wird weiter unterstützt
sudo reboot
nvidia-smi                           # muss die RTX 2070 SUPER mit 8 GB zeigen
```

## 5. In der VM: Docker + NVIDIA Container Toolkit

```bash
# Docker (offizielles Convenience-Skript oder apt-Repo von docker.com)
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER   # neu einloggen

# NVIDIA Container Toolkit (aktuelle Anleitung: docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
# Erst das Paket-Repo laut Anleitung einrichten, dann:
sudo apt install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

## 6. Claude Code installieren und Repo prüfen

```bash
sudo apt install -y git
curl -fsSL https://claude.ai/install.sh | bash     # danach neues Terminal öffnen
claude --version

git clone git@github.com:maqar424/flight-blender-render.git && cd flight-blender-render
bash scripts/check_host.sh
```

Für `git clone` braucht die VM einen bei GitHub hinterlegten SSH-Schlüssel. Ohne GitHub reicht statt `git clone` ein Kopieren des ganzen Ordners inklusive `.git`, z. B. in PowerShell:
`scp -r C:\Users\kolja\Desktop\flight-blender-render <user>@<vm-ip>:~/`

Die VM ist der Render-Rechner. Wie dort der Renderer startet und die Website findet, steht im [README](README.md), Abschnitt „Start“.

Wenn `check_host.sh` ohne `FEHLER` durchläuft, kann Claude Code mit `PROMPT.md` loslegen.

## Bekannte Stolpersteine

- **Code 43 / Treiber lädt nicht:** bei aktuellen NVIDIA-Treibern selten; sonst in der VM-Config `cpu: host,hidden=1` probieren.
- **Reset-Bug / Karte nach VM-Neustart tot:** Host neu starten; bei Turing selten, kommt aber vor.
- **Monitor bleibt schwarz:** „Primary GPU“ in der VM setzen und Display in Proxmox auf „none“, Monitor an die RTX anschließen.
