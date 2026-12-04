# HepatoPlan

**Planification 3D d'hépatectomie à partir du scanner et de l'IRM.** Disponible en **application de bureau indépendante** (dossier [`app/`](app/README.md)) et en **extension 3D Slicer**.

![Application HepatoPlan](docs/capture_application.png)

> ⚠️ Outil de **recherche**, non certifié dispositif médical (MDR). Les résultats ne doivent pas guider seuls une décision chirurgicale.

HepatoPlan reconstruit en 3D le foie, la ou les tumeurs, les trois réseaux vasculaires (porte, artère, veines sus-hépatiques) et les voies biliaires. Il simule ensuite une résection par un plan de coupe et quantifie ce que le geste laisse au patient :

| Question chirurgicale | Ce que calcule HepatoPlan |
|---|---|
| Le foie restant suffit-il ? | Volume total, volume réséqué, **FLR en % du foie fonctionnel**, FLR standardisé (Vauthey, à partir de la surface corporelle), comparés au seuil adapté au parenchyme (20 % sain, 30 % chimiothérapie ou stéatose, 40 % cirrhose) |
| La résection est-elle carcinologique ? | **Marge** de chaque tumeur par rapport au plan ; alerte si R1/R2 |
| Quels pédicules vais-je couper ? | Nombre et **diamètre des sections** sur chaque réseau (alerte si ≥ 5 mm) |
| Le foie restant reste-t-il perfusé et drainé ? | **Territoires du foie restant déconnectés** de leur tronc : dévascularisation portale ou artérielle, congestion veineuse, défaut de drainage biliaire. Leur volume est soustrait du FLR pour donner un **FLR fonctionnel** |
| Quels segments sont emportés ? | Volume de chaque segment de Couinaud et pourcentage réséqué |
| Où couper pour le meilleur compromis ? | **Optimiseur** : explore des milliers d'orientations, garde la marge cible, maximise le FLR fonctionnel et pénalise les grosses sections |

## Installation dans 3D Slicer (testé avec Slicer 5.12.4)

![HepatoPlan dans Slicer](docs/capture_slicer.png)

1. Télécharger ce dossier.
2. Dans Slicer : *Edit → Application Settings → Modules → Additional module paths*, ajouter le dossier `HepatoPlan/HepatoPlan` (celui qui contient `HepatoPlan.py`), puis redémarrer.
3. Le module apparaît dans la catégorie **Chirurgie → HepatoPlan**.
4. Dépendances : `scipy` et `scikit-image` (dans la console Python de Slicer : `slicer.util.pip_install("scipy scikit-image")`). TotalSegmentator est proposé à l'installation au premier usage. Il est fortement conseillé d'avoir un GPU NVIDIA : sans GPU, comptez de 10 à 30 minutes par scanner.

## Utilisation

1. **Données** : charger le scanner (temps portal) et, si disponible, la bili-IRM T2. Le bouton *Charger le fantôme de démonstration* permet de découvrir le module sans données.
2. **Segmenter le scanner** : TotalSegmentator segmente le foie, la VCI et le tronc porte, puis les vaisseaux intra-hépatiques et la tumeur, puis les segments de Couinaud. Les vaisseaux intra-hépatiques sont séparés automatiquement en réseau **porte** et réseau **sus-hépatique** par croissance compétitive depuis le tronc porte et la VCI.
   *Il faut toujours relire et corriger la segmentation dans Segment Editor.* Une segmentation existante (manuelle, IRCAD, etc.) fonctionne aussi : les segments sont reconnus par leur nom, en français ou en anglais.
3. **Voies biliaires depuis l'IRM** : recalage de l'IRM sur le scanner (rigide puis B-spline, information mutuelle restreinte au foie), puis rehaussement des canaux hyperintenses (filtre de Frangi). Méthode de premier niveau, à corriger manuellement.
4. **Patient** : qualité du parenchyme, poids et taille (pour le FLR standardisé), marge cible.
5. **Plan de coupe** : soit *Placer un plan* (3 clics, puis déplacement à la souris : l'analyse se met à jour en direct), soit *Proposer un plan*, qui lance l'optimisation.
6. **Résultats** : rapport dans le panneau, et en 3D le foie restant (vert), la zone réséquée (rouge), les territoires dévascularisés (orange) et congestifs (violet). Le rapport s'exporte en Markdown et en JSON.

## Ligne de commande (sans Slicer, traitement par lots)

```bash
cd HepatoPlan
pip install numpy scipy SimpleITK scikit-image TotalSegmentator
python -m HepatoPlanLib.cli segment scanner.nii.gz seg.nii.gz
python -m HepatoPlanLib.cli bile scanner.nii.gz irm_t2.nii.gz seg.nii.gz seg_bili.nii.gz
python -m HepatoPlanLib.cli optimize seg_bili.nii.gz --quality chimiotherapie --weight 72 --height 170 \
       --margin 10 --report rapport.md --json rapport.json --masks resultat.nii.gz
python -m HepatoPlanLib.cli analyze seg.nii.gz --point 10 -20 30 --normal 1 0 0 --report rapport.md
```

Convention des étiquettes (`HepatoPlanLib/labels.py`) : 1 foie, 2 tumeur, 3 veine porte, 4 veines sus-hépatiques, 5 artère hépatique, 6 voies biliaires, 7 VCI, 11 à 18 segments I à VIII.

## Méthodes

- **Volume hépatique** : parenchyme, plus les vaisseaux intra-hépatiques (fermeture morphologique et remplissage), sans la VCI.
- **FLR** = (foie restant − tumeur) / (foie total − tumeur). **sFLR** = foie restant / volume hépatique standard (Vauthey 2002 : −794,41 + 1267,28 × SC ; SC de Mosteller).
- **Marge** : distance signée minimale entre les voxels tumoraux et le plan.
- **Sections** : composantes connexes de l'interface coupée de chaque réseau. Le diamètre est égal à deux fois le rayon local maximal (transformée de distance).
- **Territoires à risque** : le tronc de chaque réseau est sa partie extra-hépatique (ou la jonction avec la VCI pour les sus-hépatiques, ou un point fourni). Après la coupe, les branches du foie restant qui ne sont plus connectées au tronc sont « orphelines ». Leur territoire est l'ensemble des voxels du foie restant dont le vaisseau encore présent le plus proche est orphelin (partition de Voronoï). Les fragments déjà déconnectés avant la coupe (défauts de segmentation) sont ignorés.
- **Optimiseur** : pour chaque normale, le décalage optimal place le plan exactement à la marge cible de la tumeur. Une première passe évalue 2 000 orientations par projection de nuages de points. Les 8 meilleurs plans suffisamment différents (≥ 15°) sont ensuite analysés complètement et classés par score = FLR fonctionnel − 1 point par section ≥ 5 mm − pénalités de marge et de FLR insuffisant.

## Limites connues et pistes de recherche

- Le plan est **unique et plat**. Les transections réelles sont souvent courbes (ligne de Cantlie, plans guidés par la veine sus-hépatique moyenne), et les métastases multiples demandent plusieurs résections atypiques. Prochaine étape : surface de coupe déformable (B-spline ou markups courbes) et résections multiples.
- Les **voies biliaires** sur IRM utilisent un filtre classique. Il faudrait entraîner un nnU-Net sur des bili-IRM annotées. Les jeux publics sont rares : 3D-IRCADb contient des voies biliaires sur scanner pour quelques cas.
- La séparation **porte / sus-hépatique** est heuristique aux croisements.
- L'**artère hépatique** n'est pas segmentée par TotalSegmentator : il faut la segmenter manuellement sur le temps artériel ou entraîner un modèle dédié.
- Validation : comparer la volumétrie au volume réséqué pesé et le FLR prédit au volume post-opératoire, et corréler les territoires à risque à la morbidité (insuffisance hépatique post-hépatectomie ISGLS, fistule biliaire).

## Données publiques utilisables

- **MSD Task08 Hepatic Vessel** : 443 scanners portaux, vaisseaux et tumeurs annotés.
- **3D-IRCADb-01** : 20 scanners avec foie, tumeurs, porte, sus-hépatiques, artère et voies biliaires.
- **LiTS / MSD Task03** : foie et tumeurs.
- **CHAOS** : IRM T1 et T2 du foie (segmentation d'organes).

## Développement

```bash
pip install numpy scipy SimpleITK scikit-image pytest
pytest -q            # tests sur fantôme synthétique
```

Architecture : `HepatoPlan/HepatoPlan.py` contient l'interface et le lien avec la scène Slicer. `HepatoPlan/HepatoPlanLib/` contient le calcul pur (numpy/scipy), testable et réutilisable hors de Slicer.

## Exemple

Scanner réel du jeu public MSD *Hepatic Vessel* (cas 265). Le foie, la VCI et le tronc porte ont été segmentés par TotalSegmentator, les vaisseaux et la tumeur proviennent des annotations d'experts. Le plan a été proposé par l'optimiseur (marge cible 10 mm) : FLR 65,6 %, une section portale de 7,5 mm. Rapport complet : `docs/exemple_msd_cas265_rapport.md`.

![Cas 265](docs/exemple_msd_cas265.png)
