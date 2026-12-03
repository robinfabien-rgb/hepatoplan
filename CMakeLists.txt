cmake_minimum_required(VERSION 3.16.3...3.19.7 FATAL_ERROR)

project(HepatoPlan)

set(EXTENSION_HOMEPAGE "https://github.com/")
set(EXTENSION_CATEGORY "Chirurgie")
set(EXTENSION_CONTRIBUTORS "Projet de recherche HepatoPlan")
set(EXTENSION_DESCRIPTION "Planification 3D d'hépatectomie : vaisseaux, voies biliaires, plan de coupe, volumétrie et territoires à risque (outil de recherche).")
set(EXTENSION_ICONURL "")
set(EXTENSION_SCREENSHOTURLS "")
set(EXTENSION_DEPENDS "NA")

find_package(Slicer REQUIRED)
include(${Slicer_USE_FILE})

add_subdirectory(HepatoPlan)

include(${Slicer_EXTENSION_GENERATE_CONFIG})
include(${Slicer_EXTENSION_CPACK})
