# Installation du serveur IA CDGX depuis une clé USB (sans internet)

## Contenu de la clé
| Fichier | Rôle |
|---|---|
| `install-offline.sh` | le script d'installation |
| `VERSION` | numéro de version, par exemple `1.0.1` |
| `cdgx-all-<version>.tar` | les 3 images Docker : tx2, mqtt-service, postgres |
| `docker-compose.yml`, `.env.example`, `check.sh`, `db-init/` | configuration |
| `docker-compose` | le programme docker-compose (installé s'il manque sur le Jetson) |

## Avant de commencer (sur le Jetson)
```bash
cat /etc/nv_tegra_release        # JetPack 4.6 (R32, REVISION 6.x)
docker --version                 # Docker présent
docker info | grep -i runtime    # "nvidia" doit apparaître
df -h /                          # au moins 6 Go libres
```
Réseau : le Jetson doit joindre le broker MQTT du MDR-6 et le serveur Milestone en HTTPS (port 443) :
```bash
curl -k -s -o /dev/null -w "%{http_code}\n" https://192.168.254.197/IDP/.well-known/openid-configuration   # doit afficher 200
```

## Installation
1. Copier le contenu de la clé dans un dossier du Jetson, par exemple `/home/nvidia/cdgx-usb`.
2. Première exécution : charge les images, crée `/opt/cdgx/.env` et pose 4 questions
   (nom du train, URL Milestone, utilisateur et mot de passe Milestone).
   ```bash
   cd /home/nvidia/cdgx-usb && sudo bash install-offline.sh
   ```
3. Vérifier le fichier `.env` (adresse du broker MQTT, `TRAIN_ID`) :
   ```bash
   sudo nano /opt/cdgx/.env
   ```
4. Deuxième exécution : démarre tout et lance `check.sh` :
   ```bash
   sudo bash install-offline.sh
   ```
5. Ouvrir `http://<IP du Jetson>:8000`, ajouter les caméras et dessiner les lignes de comptage.
6. Tester une alarme (poignée d'alarme / bouton d'appel) et vérifier dans le Smart Client de Milestone.

Le mot de passe Milestone ne doit contenir ni `$`, ni `#`, ni guillemets, ni espaces.

## Mise à jour
Même chose avec une nouvelle clé (nouveau `VERSION` et nouveau `.tar`) : le `.env` est conservé.

## Retour arrière
Remettre la clé de la version précédente et relancer `sudo bash install-offline.sh`.

## En cas de problème
```bash
docker ps -a
docker logs --tail 40 tx2_service
docker logs --tail 40 mqtt_bridge_service
cd /opt/cdgx && bash check.sh
```
