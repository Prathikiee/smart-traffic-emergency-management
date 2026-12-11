# SUMO Simulation Assets

This directory holds Eclipse SUMO network and route definitions matching `config/city_grid.json` (`INT-01`..`INT-06` and `EDGE_01_02`..`EDGE_06_03`).

## Generating the Network (Once SUMO Is Installed)
```powershell
netconvert --node-files=city_grid.nod.xml --edge-files=city_grid.edg.xml --output-file=city_grid.net.xml --tls.guess=true
```
