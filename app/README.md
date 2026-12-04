# HepatoPlan : application de bureau

Application indépendante (sans 3D Slicer) pour planifier une hépatectomie : reconstruction 3D, plan de coupe manipulable à la souris, analyse en temps réel, proposition automatique du meilleur plan et rapport imprimable.

> ⚠️ Outil de recherche, non certifié dispositif médical.

## Lancer l'application

**Option 1 : exécutable (sans installation).** Récupérer `HepatoPlan-windows.zip` ou `HepatoPlan-macos.zip` dans l'onglet *Actions* ou *Releases* du dépôt GitHub (construit automatiquement par `.github/workflows/build-app.yml`), décompresser, puis double-cliquer sur `HepatoPlan.exe` ou `HepatoPlan.app`.
*Sur Mac, au premier lancement : clic droit → Ouvrir, car l'application n'est pas signée.*

**Option 2 : depuis les sources.** Il faut Python 3.10 ou plus récent ([python.org](https://www.python.org/downloads/) ; sous Windows, cocher « Add Python to PATH »). Ensuite, double-cliquer sur :
- Windows : `Lancer HepatoPlan (Windows).bat`
- Mac : `Lancer HepatoPlan (Mac).command`

Le premier lancement installe les dépendances (quelques minutes). L'application s'ouvre ensuite dans sa propre fenêtre.

En ligne de commande : `python -m hepatoplan_app` (ajouter `--browser` pour ouvrir l'application dans le navigateur).

## Utilisation

1. **Démo** : un foie synthétique pour découvrir l'interface.
2. **Ouvrir un examen** : un scanner (NIfTI, NRRD ou dossier DICOM) accompagné d'une segmentation HepatoPlan (produite par le module Slicer, la ligne de commande `HepatoPlanLib.cli segment`, ou une segmentation manuelle). Sans segmentation, l'application propose la segmentation automatique si TotalSegmentator est installé (`pip install TotalSegmentator`).
3. **Plan de coupe** : déplacer ou pivoter les poignées dans la vue 3D (touches `T` et `R`). La jauge, les volumes, les marges et les territoires à risque se mettent à jour immédiatement. Les coupes 2D affichent la ligne de transection, la molette change de coupe et un clic recentre les autres vues.
4. **Proposer le meilleur plan** : l'optimiseur classe 8 plans candidats. Cliquer sur un candidat pour l'afficher.
5. **Rapport** : page imprimable (et exportable en PDF) avec la vue 3D.

## Architecture

- `hepatoplan_app/server.py` : serveur local FastAPI (écoute uniquement sur 127.0.0.1).
- `hepatoplan_app/case.py` : chargement des images, maillages 3D (marching cubes avec interpolation par distance signée pour les coupes épaisses), coupes 2D, appel au moteur `HepatoPlanLib`.
- `hepatoplan_app/static/` : interface (HTML/CSS/JS, three.js intégré, aucune ressource en ligne).
- `HepatoPlan.spec` : empaquetage PyInstaller.
