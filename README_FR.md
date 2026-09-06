# Telecom Agent

[English](README.md) | Français | [简体中文](README_CN.md)

Un assistant de campus pour **Télécom Paris / IP Paris**, avec une interface
conversationnelle fondée sur un LLM, les échéances des devoirs Moodle, les emplois
du temps et les notes SynapseS, des rappels, la messagerie, des bots Telegram et
WeChat, ainsi qu'une interface Web locale de configuration.

**Télécom Paris dispose actuellement d'une intégration opérationnelle. Les comptes
et les boîtes mail des autres établissements peuvent être enregistrés séparément,
mais leur connexion, leurs requêtes académiques et les opérations sur plusieurs
boîtes mail ne sont pas encore implémentées.**

Ce projet est un fork d'un assistant de campus de la SJTU. Le paquet Python
s'appelle `telecom_agent` et la commande est `telecom-agent`.

Consultez le [guide d'utilisation complet](docs/GUIDE.fr.md) pour la configuration,
les commandes, le choix de la langue, le dépannage et les limites actuelles.

## Installation

Vous avez besoin de Git et de **Python 3.10 ou version ultérieure**. Récupérez le projet :

```bash
git clone https://github.com/pursuingz/ipp-agent.git
cd ipp-agent
```

Windows PowerShell :

```powershell
powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```

macOS / Linux :

```bash
bash install/install.sh
```

Le programme d'installation crée un environnement `.venv` dans le projet, installe
le paquet et Chromium pour Playwright, puis lance l'assistant de configuration.
L'installation manuelle est décrite dans le guide. Sous macOS/Linux, `--no-setup`
permet de ne pas lancer l'assistant, et `--skip-playwright` de ne pas installer Chromium.

## Première configuration

La première configuration interactive vous demande, en anglais, de choisir entre
**简体中文, English et Français**. Ce choix est enregistré pour l'assistant de
configuration, la CLI, l'interface Web, les bots et les notifications. Les pages
des établissements, les contenus d'origine et les journaux de logiciels tiers
conservent leur langue d'origine.

Suivez les instructions pour configurer :

1. Votre fournisseur de modèles, votre clé API et votre modèle. Un compte API LLM est nécessaire pour la conversation.
2. Votre identifiant et votre mot de passe de campus Télécom Paris.
3. Votre boîte mail scolaire facultative, dont l'adresse peut différer de l'identifiant de campus.
4. Si vous le souhaitez, les comptes et boîtes mail d'autres établissements, enregistrés en vue de leur intégration future.

Les paramètres existants sont conservés. Une nouvelle copie du dépôt sur le même
ordinateur peut réutiliser les mêmes paramètres enregistrés. La saisie des mots
de passe est masquée.

Connectez-vous ensuite à l'établissement :

```bash
telecom-agent login --school telecom-paris --show
```

L'option `--show` affiche le navigateur. Une configuration enregistrée ne prouve
pas que la connexion a réussi : vérifiez l'accès à partir du résultat de la connexion réelle.

## Utilisation quotidienne

```bash
telecom-agent                    # Démarrer une conversation
telecom-agent ddl                # Échéances des devoirs
telecom-agent schedule           # Emploi du temps de la semaine
telecom-agent grades             # Notes
telecom-agent doctor             # Chemins des données d'exécution et état de la configuration
telecom-agent web                # Interface locale de configuration, localhost:7860
```

Les commandes du campus fonctionnent sans clé LLM ; la conversation et les bots
en nécessitent une. Exécutez `telecom-agent --help` pour afficher toutes les commandes.
Utilisez `telecom-agent --lang fr ddl` pour changer la langue d'une seule exécution,
sans modifier votre préférence enregistrée.

## Comptes des établissements et messagerie

Vous pouvez configurer les comptes individuellement par la suite, sans reprendre
la configuration du modèle :

```bash
telecom-agent setup --school
telecom-agent setup --email
telecom-agent setup --school telecom-paris --email
telecom-agent setup --school polytechnique
```

Sans identifiant d'établissement, une liste numérotée permet de faire votre choix.
Les valeurs existantes peuvent être conservées ou modifiées. Ces commandes
n'installent pas de dépendances, ne testent pas les connexions réelles et ne lancent
pas de conversation.

Les informations des autres établissements restent séparées du compte et de la
boîte mail Télécom Paris. Les enregistrer n'active pas les intégrations non prises en charge.

## Fonctions facultatives et sécurité

- Les bots Telegram et WeChat partagent les outils de l'assistant ; les dépendances
  facultatives et la configuration des comptes sont décrites dans le guide.
- Les bilans quotidiens, les rappels, les notifications proactives et la surveillance
  des e-mails peuvent fonctionner en arrière-plan grâce à `telecom-agent install-daemons`.
- `telecom-agent mcp` expose les outils du campus à d'autres agents IA. Il est aussi
  possible d'enregistrer des serveurs MCP externes et des compétences fondées sur des instructions textuelles.
- La génération de figures MATLAB est disponible lorsque MATLAB est installé et
  que `MATLAB_PATH` est configuré.

L'exécution de Python dans la CLI interactive exige une confirmation explicite
et utilise les permissions de votre compte courant ; elle ne s'effectue pas dans
un bac à sable. Les interfaces Web et bots refusent l'exécution de code Python
arbitraire. L'envoi d'e-mails ne dispose pas encore du même mécanisme de confirmation
imposé côté hôte. La surveillance des e-mails peut transmettre les objets et des
aperçus du corps des messages à Telegram. Lisez les notes de sécurité et de
confidentialité du guide avant d'utiliser ces fonctions.

## Données d'exécution

La configuration et les fichiers d'état sont conservés par défaut hors du répertoire du dépôt :

- Linux : `~/.local/share/telecom-agent`
- macOS : `~/Library/Application Support/telecom-agent`
- Windows : généralement `%LOCALAPPDATA%\telecom-agent\telecom-agent`

`telecom-agent doctor` affiche les chemins réels. `TELECOM_AGENT_HOME` permet de
redéfinir le répertoire des données d'exécution. Les anciens paramètres peuvent
être migrés au premier lancement.

Ne commitez pas d'identifiants, de fichiers d'état d'exécution ou de captures d'écran
contenant des secrets. Ne remplacez jamais votre configuration enregistrée par
un fichier d'exemple pour réinitialiser la configuration.

## Développement

Les règles communes du projet et son architecture sont décrites dans [AGENTS.md](AGENTS.md).
Après avoir modifié du code utilisé par un service en cours d'exécution, consultez
la [note sur le rechargement des services](docs/reload-after-code-changes.md).

```bash
python -m pytest
```

Sous Windows, utilisez l'environnement virtuel du projet :

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Les tests automatisés ne remplacent pas la validation avec les services réels
des établissements, les boîtes mail et les bots.
