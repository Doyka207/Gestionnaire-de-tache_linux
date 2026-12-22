# Gestionnaire des tâches Linux

Application GTK4 / Libadwaita épurée inspirée du Gestionnaire des tâches Windows, conçue nativement pour Linux.

## Fonctionnalités

- **Processus** : Vue claire et groupée par application (via `.desktop` et cgroups systemd `app.slice`), avec séparation *Applications / Arrière-plan / Système*, barre KPI cliquable, coloration thermique CPU/Mémoire/Disque, recherche instantanée, menu contextuel et bouton *Fin de tâche*.
- **Performances** : Graphiques temps réel en Cairo (CPU global et par cœur logique, Mémoire/Swap, Disques physiques + partitions montées, Réseau RX/TX, GPU NVIDIA/DRM) avec liste des applications les plus consommatrices.
- **Démarrage & Services** : Applications au démarrage XDG (`~/.config/autostart`, `/etc/xdg/autostart`) avec interrupteur d'activation utilisateur, et liste des services `systemd`.
- **Utilisateurs** : Consommation CPU/RAM agrégée par utilisateur Linux.
- **Détails** : Tableau technique complet (PID, PPID, RSS, VMS, Threads, Nice, Temps CPU, ligne de commande) et inspecteur détaillé (fichiers ouverts, connexions réseau, signaux POSIX, priorité `nice`).

## Lancement

```bash
./gestionnaire-taches
```

Ou avec Python :

```bash
python3 -m task_manager.main
```

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Empaquetage AppImage

Le dossier [packaging/](file:///home/limule/Gestionnaire%20de%20tache%20linux/packaging) contient l'entrée `.desktop`, les métadonnées AppStream, l'icône SVG, `AppRun` et le script de génération :

```bash
./packaging/build_appimage.sh
```

Cela génère l'exécutable `build/Gestionnaire-des-taches-x86_64.AppImage` en utilisant `tools/appimagetool-x86_64.AppImage` et `tools/runtime-x86_64` (ou `appimagetool` du système s'il est installé). Pour lancer directement l'AppImage :

```bash
./build/Gestionnaire-des-taches-x86_64.AppImage
```

