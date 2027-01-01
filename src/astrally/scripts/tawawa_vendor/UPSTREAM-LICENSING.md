# Licensing and asset provenance

## Software

Tawawa Engine software is distributed under the [MIT License](../tawawa-LICENSE.txt). This grant applies to the project code, not third-party assets or dependencies. The generated `index.html` contains both software and embedded model data; the respective licenses apply to their respective portions.

## Body mesh

- Original: [basemash_female_facetypeC](https://sketchfab.com/3d-models/basemash-female-facetypec-1d2ccc938e2445098d4077130d7ef8d3)
- Creator: [HyeonE](https://sketchfab.com/shindh0021)
- License: [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/)
- Modifications: torso extraction, preparation of simulation and render meshes, rigging and derived geometry data.

The adapted mesh and mesh-derived data in `assets/model-data.js` and `index.html` retain the CC BY 4.0 attribution. Attribution also appears in the application's View panel. No endorsement by the original artist is implied.

## Dependency

[Three.js r128](https://github.com/mrdoob/three.js) (MIT) is loaded from [cdnjs](https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js), not bundled here.

## Astrally distribution

The bundled JavaScript and mesh data are byte-identical inputs from Tawawa Engine
commit [f0e52b9](https://github.com/Cartelet0423/Tawawa_Engine/tree/f0e52b96778b6b9a628893f040261b98a58e9bd0).
Astrally invokes the fixed-step subset headlessly. Reference OBJ meshes and
displacement data derived from the bundled model retain the CC BY 4.0 attribution.
