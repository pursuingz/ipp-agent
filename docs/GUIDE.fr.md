# Guide d'utilisation de Telecom Agent (français)

[English](GUIDE.en.md) | Français | [简体中文](GUIDE.zh-CN.md)

[Présentation du projet](../README_FR.md)

Telecom Agent est un assistant de campus en ligne de commande destiné aux étudiants
de Télécom Paris / IP Paris. Il regroupe, pour plusieurs établissements, les
**échéances des devoirs (Moodle)**, l'**emploi du temps et les notes (SynapseS)**,
et propose un **assistant conversationnel fondé sur un LLM** capable d'utiliser
ces fonctions, ainsi que des bots Telegram et WeChat.

> Version concernée : mise à jour des instances et de l'état des capacités (2026-09-08).
> Utilisez `telecom-agent` depuis l'environnement de l'instance sélectionnée (§2.1).

---

## 1. Fonctionnalités

| Fonction | Commande | Source des données |
|---|---|---|
| Regroupement des échéances de devoirs (DDL) | `telecom-agent ddl` | Devoirs Moodle (IP Paris) |
| Emploi du temps | `telecom-agent schedule` | Calendrier SynapseS |
| Notes | `telecom-agent grades` | Relevé de notes SynapseS |
| Assistant conversationnel | `telecom-agent` (par défaut) ou `telecom-agent chat` | Les trois sources ci-dessus, ainsi que les rappels, les e-mails, l'exécution de code, etc. |
| Bots | `telecom-agent telegram-bot` / `wechat-bot` | Mêmes fonctions que l'assistant conversationnel |

Le fonctionnement multiétablissement consiste à **parcourir tous les établissements
activés** : les échéances sont réunies en un seul ensemble, tandis que les conflits
dans les emplois du temps et les notes sont résolus selon `priority` (la valeur
numérique la plus faible est prioritaire). Seul `telecom-paris` dispose actuellement
d'une intégration opérationnelle. Pour les autres établissements, dont polytechnique,
seul l'enregistrement séparé des comptes et des informations de messagerie est
disponible ; ils restent désactivés en attendant leur intégration.
Enregistrer ces informations n'active ni la connexion réelle aux services du campus,
ni la consultation des cours, ni l'envoi, la réception ou la surveillance de plusieurs boîtes mail.

---

## 2. Démarrage rapide : installation

**Python ≥ 3.10** est requis. Le script d'installation crée un environnement `.venv`
et installe le projet en mode éditable.

Commencez par récupérer le projet depuis GitHub, puis placez-vous dans son répertoire :

```bash
git clone https://github.com/pursuingz/ipp-agent.git
cd ipp-agent
```

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File .\install\install.ps1
```
```bash
# macOS / Linux
bash install/install.sh
```

Installation manuelle :
```bash
python -m venv .venv
# Windows : .venv\Scripts\activate    macOS/Linux : source .venv/bin/activate
pip install -e .
python -m telecom_agent setup
```

La connexion nécessite **Playwright + Chromium** pour automatiser le navigateur.
Si le script ne les a pas installés, ajoutez-les manuellement :
```bash
pip install playwright && python -m playwright install chromium
```

Après avoir terminé la configuration, `telecom-agent doctor` permet de consulter
les chemins des données d'exécution et l'état de la configuration.

### 2.1 Choisir une installation et une instance

Pour une installation non rattachée, la configuration interactive demande la langue
**avant** la vérification locale en lecture seule. Si celle-ci conclut avec certitude
à l'absence d'instance existante, la configuration continue sans rapport d'inventaire,
menu de conflit ni inventaire complet des fonctions. Les vérifications restent
actives, ainsi que la confirmation de chaque modification de service. Sinon, quatre choix sont proposés :

| Choix | Effet |
|---|---|
| Utiliser l'ancienne installation | Garder son point d'entrée et terminer la configuration ici |
| Reprendre en conservant les données | Rattacher cette installation à l'ancienne instance et conserver son répertoire de données |
| Créer une instance indépendante | Repartir de paramètres vierges, avec un répertoire de données, des noms de tâches et un port Web séparés |
| Quitter | Ne pas modifier les installations existantes |

La recherche couvre des emplacements et tâches locaux connus, pas tous les clones
du disque. Une vérification incomplète, une configuration endommagée ou un refus
d'accès ne constituent pas un résultat vide ; les tâches inconnues ne sont pas
remplacées automatiquement. Annuler la vérification ne modifie ni les identifiants,
ni les tâches, ni le PATH existants. Les fichiers téléchargés ne sont pas supprimés.

Le fichier `.telecom-instance.json` de chaque installation enregistre son rattachement,
sans identifiants ; ne le commitez pas. Une installation déjà rattachée continue avec
son instance sans répéter le menu. Une instance indépendante n'importe pas les
identifiants d'un ancien dépôt ou de l'environnement hérité. Cette séparation ne rend
pas sûr l'usage simultané du même compte/jeton de bot par deux instances.

**Commande par défaut** : l'installateur ne peut proposer de modifier le PATH qu'après
la réussite de la configuration pendant cette session de l'installateur et votre
consentement explicite, pour une première
installation sans ancienne instance ou une reprise. Une configuration terminée
auparavant n'autorise pas une exécution ultérieure de l'installateur. Une instance indépendante ne
remplace jamais le point d'entrée par défaut. Depuis le répertoire choisi :

```powershell
.\.venv\Scripts\telecom-agent.exe doctor
```
```bash
./.venv/bin/telecom-agent doctor
```

Vous pouvez aussi utiliser `python -m telecom_agent doctor` dans l'environnement
virtuel sélectionné pour cette instance. Remplacez `doctor` par `setup`, `web` ou
une autre commande. Changer de répertoire ne change pas la résolution de `telecom-agent` par le PATH.

---

## 3. Configuration : LLM, établissements et identifiants

Les fichiers `config.json`, `agent_config.json` et `.env` se trouvent dans le
**répertoire de données de l'instance sélectionnée**, hors de son dépôt source.
Les nouvelles instances gérées utilisent normalement :

- Linux : `~/.local/share/telecom-agent/instances/<id>`
- macOS : `~/Library/Application Support/telecom-agent/instances/<id>`
- Windows : `%LOCALAPPDATA%\telecom-agent\telecom-agent\instances\<id>`

Le chemin affiché par `telecom-agent doctor` fait foi. Une reprise conserve l'ancien
répertoire, qui peut suivre une organisation antérieure. L'usage explicite de
`TELECOM_AGENT_HOME` reste compatible avec les répertoires anciens ou personnalisés.
Un nouveau clone suit le choix du §2.1 : l'instance indépendante repart de zéro,
sans migration automatique des anciens paramètres ou identifiants ; la reprise
conserve délibérément les données choisies.

> Après le choix de l'instance, `telecom-agent setup` vérifie **LLM → compte
> Télécom Paris et boîte mail facultative → ajout facultatif d'autres établissements
> → Playwright**. Les paramètres existants sont conservés. Après l'étape consacrée
> à l'établissement principal, l'assistant propose d'en ajouter d'autres ; par défaut,
> aucun n'est ajouté. Cette proposition reste accessible même si le compte principal
> est déjà configuré ou si l'étape de messagerie a été ignorée. La messagerie n'est pas
> un prérequis pour consulter les données du campus. Lors d'une première configuration
> standard, le registre des établissements est initialisé automatiquement s'il manque (§3.2).

La sortie est concise pour les installations nouvelles ou réutilisées, y compris
en mode non interactif. Toutes les vérifications passives restent exécutées ;
saisissez `status` dans l'assistant interactif pour consulter les dépendances,
les chemins et le catalogue complet. Les erreurs et les reprises d'anciennes
tâches non résolues restent visibles. Le récapitulatif distingue les paramètres
enregistrés/réutilisés des connexions vérifiées et affiche une seule fois les
commandes pour les comptes et la messagerie ; `help` les rappelle.
**Terminer l'assistant ne signifie pas que toutes les fonctions sont prêtes.**
Après la configuration locale du campus, lancez `telecom-agent login` pour vérifier l'accès réel.

Les modifications d'arrière-plan restent soumises à une confirmation individuelle
(§9.2), avec non par défaut sur Entrée. Les rappels, la reprise des anciennes tâches
et le démarrage Web à l'ouverture de session sont expliqués avant confirmation.
Enregistrer les paramètres ne prouve ni l'activation ni la livraison d'une notification ;
le mode écriture seule annonce uniquement les définitions/paramètres enregistrés.
Les tâches ignorées restent inchangées ; conservez l'ancienne installation si la reprise est incomplète.

### 3.1 Fournisseur LLM : nécessaire pour l'assistant conversationnel

L'outil **n'inclut pas** de LLM : vous devez disposer de votre propre clé API.
Le plus simple est d'exécuter `telecom-agent setup`, qui vous guide pour saisir
la clé, choisir le modèle et tester la connexion, puis enregistre le tout dans
`agent_config.json`. Vous pouvez aussi renseigner manuellement `.env`.
L'ordre de priorité est : `agent_config.json` > `OPENAI_*` > `DEEPSEEK_*`.

L'assistant de configuration utilise actuellement DeepSeek par défaut, via une
interface compatible OpenAI, avec les deux modèles prédéfinis ci-dessous.
Choisissez un modèle effectivement disponible pour votre compte API :
```ini
DEEPSEEK_API_KEY=sk-...
DEEPSEEK_MODEL=deepseek-v4-flash   # Valeur par défaut actuelle ; autre choix prédéfini : deepseek-v4-pro
# DEEPSEEK_BASE_URL=https://api.deepseek.com
```
Vous pouvez également utiliser OpenAI, toute interface compatible, ou Anthropic
Claude (dont le nom de modèle commence par `claude`) :
```ini
OPENAI_API_KEY=sk-...
# OPENAI_BASE_URL=https://api.openai.com/v1
# OPENAI_MODEL=gpt-4o
# ANTHROPIC_API_KEY=sk-ant-...
```
> Dans la conversation, la commande `/model` permet de changer à tout moment
> le modèle, l'URL de base ou la clé.
> Les commandes `ddl` / `schedule` / `grades` / `login` ne nécessitent pas de clé LLM ;
> seuls `chat` et les bots en ont besoin.

**Des paramètres de modèle enregistrés ne prouvent pas que la connexion à l'API
a été vérifiée.** La saisie interactive du modèle déclenche un test de connexion.
En revanche, lorsque vous réutilisez des paramètres existants ou les enregistrez
au moyen d'arguments, l'état de la configuration ne suffit pas à conclure qu'un
appel API a réussi.

### 3.2 Configuration ciblée des établissements et de la messagerie

La configuration standard avec `setup` initialise les établissements par défaut
**uniquement si le champ `schools` est totalement absent** de `config.json` :
Télécom Paris est alors activé avec les paramètres Moodle / SynapseS fournis par
le programme, tandis que les autres établissements prédéfinis restent désactivés.
Une liste explicitement vide, les états désactivés, les établissements personnalisés,
les adresses de services, les priorités et les préférences de langue sont conservés.
N'écrasez pas votre `config.json` avec `config.example.json` ; recopier manuellement
l'exemple n'est pas nécessaire pour vous connecter.

Pour compléter ou modifier un compte ultérieurement, utilisez directement ces commandes :

| Commande | Fonction |
|---|---|
| `telecom-agent setup --school` | Choisir un établissement dans une liste numérotée, puis configurer son compte de campus et, éventuellement, sa boîte mail |
| `telecom-agent setup --school polytechnique` | Configurer directement cet établissement ; les informations sont seulement enregistrées, en attendant l'intégration |
| `telecom-agent setup --email` | Choisir un établissement, puis configurer uniquement sa boîte mail, sans ressaisir le compte de campus |
| `telecom-agent setup --school telecom-paris --email` | Configurer uniquement la boîte mail principale de Télécom Paris |

La liste distingue « compte enregistré » et « intégration disponible ». Pour un
établissement non encore intégré, les limites sont annoncées avant la collecte
des identifiants. L'enregistrement du compte ne l'active pas automatiquement.
Passer à `enabled: true` ne rend pas opérationnel un établissement dépourvu d'adaptateur.

Ces commandes ciblées ne reconfigurent pas le LLM, n'installent ni navigateur ni
service d'arrière-plan et se terminent sans ouvrir de conversation. Vous pouvez
conserver ou modifier les informations existantes ; pour garder un mot de passe
déjà enregistré, appuyez simplement sur Entrée. Sa valeur n'est jamais affichée.
Modifier uniquement la messagerie ne change pas le compte de campus et n'écrase
ni les comptes ni les boîtes mail des autres établissements. Ne passez pas de mot
de passe en argument de ligne de commande.

Même si vous n'ajoutez pas d'autre établissement pendant la configuration standard,
l'assistant affiche les commandes permettant de configurer ensuite les comptes et
la messagerie. Avec `--yes` ou une entrée non interactive, aucune question supplémentaire
n'est posée. Pour modifier interactivement un compte, lancez les commandes ciblées
ci-dessus dans un terminal.

### 3.3 Identifiants par établissement : `.env`, jamais dans Git

Les noms des variables suivent la forme
`SCHOOL_<ID DE L'ÉTABLISSEMENT EN MAJUSCULES, TIRETS REMPLACÉS PAR DES TIRETS BAS>_USERNAME / _PASSWORD` :
```ini
SCHOOL_TELECOM_PARIS_USERNAME=votre-identifiant-telecom
SCHOOL_TELECOM_PARIS_PASSWORD=votre-mot-de-passe
```
> Les identifiants sont conservés uniquement dans le fichier `.env` local :
> ils ne sont ni téléversés, ni consignés dans les journaux, ni placés dans le code.

Pour la première configuration, exécutez simplement `telecom-agent setup`.
La saisie des mots de passe du campus et de la messagerie est masquée dans le terminal.
Les arguments de configuration automatisée `--school-username` / `--email-username`
permettent de préremplir les identifiants ; la liste complète est disponible avec
`telecom-agent setup --help`. Aucun argument de ligne de commande n'est prévu pour
les mots de passe du campus ou de la messagerie. Si le compte de campus est déjà
configuré et que vous souhaitez ajouter la boîte mail, exécutez
`telecom-agent setup --school telecom-paris --email`. La boîte principale utilise
toujours les champs suivants :

```ini
EMAIL_USERNAME=firstname.lastname@telecom-paris.fr
EMAIL_PASSWORD=votre-mot-de-passe-mail
```

L'adresse e-mail diffère généralement de l'identifiant cerbère. Même sans messagerie
configurée, la connexion, les échéances, l'emploi du temps et les notes restent accessibles.
Les boîtes mail des autres établissements sont enregistrées séparément dans
`SCHOOL_<ID>_EMAIL_USERNAME` / `SCHOOL_<ID>_EMAIL_PASSWORD`, sans écraser les champs
`EMAIL_USERNAME` / `EMAIL_PASSWORD` de Télécom Paris.
Ces boîtes supplémentaires sont uniquement enregistrées en attendant leur intégration :
elles ne sont pas vérifiées au moyen du serveur de messagerie de Télécom Paris.
La lecture, l'envoi et la surveillance des e-mails continuent d'utiliser exclusivement
la boîte principale de Télécom Paris.

### 3.4 Configuration Web

`telecom-agent web` utilise le port attribué à l'instance, pas nécessairement `7860`.
Consultez l'adresse affichée au démarrage. `--port` permet un choix explicite ;
ne choisissez pas un port déjà occupé.

Exécutez `telecom-agent web` pour ouvrir la page de configuration locale. Elle permet
d'enregistrer le fournisseur LLM, les comptes des établissements, les boîtes mail
facultatives et les paramètres des bots. Les préréglages DeepSeek, OpenAI et Anthropic
sont disponibles, ainsi que les interfaces compatibles personnalisées.

Le formulaire Web et la conversation appliquent les mêmes règles de résolution :
les paramètres explicitement enregistrés sont prioritaires ; les champs manquants
sont complétés à partir des variables d'environnement et des valeurs prédéfinies
du fournisseur sélectionné, y compris `*_BASE_URL` / `*_MODEL`. Si une ancienne
configuration ne précise pas le fournisseur mais contient l'adresse de son API
officielle, celui-ci est reconnu et sa clé d'environnement est utilisée. En l'absence
de configuration LLM enregistrée, le Web recherche les clés dans l'ordre DeepSeek,
Anthropic, puis OpenAI ; l'ordre de repli de la CLI est décrit au §3.1.
Il est recommandé d'enregistrer une configuration complète dans le Web afin que
la CLI et le Web utilisent ensuite le même fichier `agent_config.json`.

Pour un même fournisseur, laisser le champ API Key vide conserve la clé enregistrée.
Changer de fournisseur efface la clé, l'adresse et le modèle du précédent, puis
applique les nouvelles valeurs du formulaire et les paramètres par défaut du nouveau
fournisseur. Pour une interface personnalisée, vous devez renseigner vous-même la clé,
le modèle et l'adresse ; aucune clé d'un autre fournisseur n'est réutilisée.
L'état affiché indique seulement si la configuration est complète : utilisez le test
de connexion pour vérifier l'accès réel.

---

## 4. Connexion : une étape indispensable

```bash
telecom-agent login --school telecom-paris
# Sans --school, la connexion s'effectue pour tous les établissements activés
```

La commande utilise Playwright pour l'authentification unique de l'école et
l'obtention d'un **jeton Moodle WS** pour `ddl`. Elle reconnaît la page actuelle
de Télécom Paris et l'ancien formulaire Cerbère. L'origine HTTPS et la destination
du formulaire sont vérifiées avant la saisie des identifiants ; une page d'une
école inattendue interrompt la connexion. SynapseS conserve sa **sélection de
fournisseur d'identité Shibboleth (WAYF)** distincte et peut demander une seconde
connexion. Sa session est vérifiée par une requête au calendrier. L'obtention du
jeton Moodle et la vérification SynapseS sont signalées séparément : le jeton
seul ne confirme pas l'accès à l'emploi du temps ou aux notes.

**Après une mise à jour :** lancez `telecom-agent login --show`. Si l'ancienne
entrée Moodle fournie par le projet est détectée, la connexion demande votre
accord avant de sauvegarder la configuration de l'instance choisie et de mettre
à jour uniquement cette entrée. Un refus ou une annulation ne change rien et
arrête la connexion pour cette école ; une exécution non interactive ne peut pas
autoriser la correction. Les entrées personnalisées, les autres écoles, les mots
de passe et la configuration SynapseS restent inchangés. `telecom-agent update`
met à jour le code, sans remplacer les paramètres d'école enregistrés.

**Examiner un échec :** `--show` affiche le navigateur. Vous pouvez y terminer
une vérification supplémentaire ; le programme attend jusqu'à deux minutes le
retour vers le service de l'école. Un échec Moodle ou l'absence de jeton ne
remplace pas la session enregistrée. Ne partagez jamais les mots de passe, jetons
ou liens SAML/AuthState complets dans les captures ou signalements. Les messages
suivent la langue choisie.

**Durée de validité des sessions** : le jeton Moodle et les cookies SynapseS peuvent
expirer ou être révoqués selon les règles des services de l'établissement.
Si une commande signale une absence d'authentification ou demande de vous connecter,
relancez `telecom-agent login`.

---

## 5. Commandes au quotidien

### 5.1 Échéances des devoirs : `ddl`
```bash
telecom-agent ddl                 # Devoirs à venir et échus depuis moins de 15 jours, par date croissante
telecom-agent ddl --all           # Tous les devoirs historiques renvoyés par l'API, sans limite de 15 jours
telecom-agent ddl --school telecom-paris   # Un seul établissement
```
Exemple de sortie (`✓` = devoir rendu) :
```
Due                St  School        Course — Assignment
----------------------------------------------------------------------
2026-03-14 17:00  [✓]  telecom-paris  CSC_4IG05 — Milestone 1
    https://moodle.ip-paris.fr/mod/assign/view.php?id=302867
```

### 5.2 Emploi du temps : `schedule`
```bash
telecom-agent schedule                          # Semaine en cours, du lundi au dimanche
telecom-agent schedule --from 2025-09-15 --to 2025-09-19   # Intervalle de dates donné
telecom-agent schedule --school telecom-paris
```
Exemple de sortie (`—` indique qu'aucune salle n'est renseignée) :
```
When                      Room              School        Course
Mon 15 Sep 08:30–10:00    4B01 TP INFRES    telecom-paris  Introduction to computer graphics  (Cours magistral)
```

### 5.3 Notes : `grades`
```bash
telecom-agent grades
telecom-agent grades --school telecom-paris
```
Les résultats sont présentés dans un tableau : code / semestre / coefficient /
note / ECTS / établissement / cours. La colonne des notes reste vide pour les cours
dont les résultats n'ont pas encore été publiés.

---

## 6. Dialoguer avec l'assistant

La CLI, le Web et les bots partagent un catalogue de capacités. L'assistant peut
utiliser `check_setup` pour une vue d'ensemble ou
`get_capability_details(name="reminders")` pour les prérequis, interfaces, canaux
et limites d'une capacité. Ce sont des outils de l'assistant, pas des sous-commandes
shell. Les éléments passifs portent une date de vérification et distinguent les
paramètres enregistrés, les sessions, l'installation/activation des tâches, les
chemins d'exécution, l'acceptation par un service et la réception confirmée.
Une vérification impossible reste inconnue. Ces outils ne contactent pas les
fournisseurs, n'installent rien et n'envoient aucune notification de test ; une
configuration enregistrée ne suffit pas à déclarer une fonction prête.

```bash
telecom-agent          # Ouvre la conversation par défaut ; équivaut à telecom-agent chat
```
L'assistant répond par défaut dans la langue choisie lors de la première configuration.
La présence d'une langue étrangère dans votre question ou de noms de cours en français
ne le fait pas changer automatiquement de langue. Il peut toutefois traduire dans
une autre langue si vous le lui demandez explicitement.
Ses outils comprennent `get_ddls` / `get_schedule` / `get_grades` (les mêmes données
que les trois commandes précédentes), les rappels, les e-mails, la lecture et l'analyse
de fichiers de devoirs locaux, l'exécution de Python, la récupération de pages Web,
ainsi que les extensions MCP et les compétences (« skills »).

Avant toute exécution de Python, le terminal interactif affiche le code complet
et demande votre accord dans la langue sélectionnée. Le code n'est exécuté qu'après
une réponse explicite parmi `y` / `yes`, `o` / `oui` ou « 是 » / « 确认 ».
Appuyer sur Entrée, refuser ou ne pas disposer d'un terminal interactif empêche l'exécution.
Les interfaces Web, Telegram et WeChat refusent par défaut l'exécution de code Python
arbitraire. Le code autorisé s'exécute avec les droits d'accès aux fichiers et à
l'environnement du processus courant : cette confirmation ne constitue pas un bac à sable.

Pour l'envoi d'e-mails, les instructions de l'assistant lui demandent de présenter
un brouillon et d'obtenir une confirmation préalable. Cependant, l'outil d'envoi
ne dispose pas encore du même mécanisme de confirmation obligatoire côté hôte que
Python. Ce point reste à compléter : une consigne conversationnelle ne doit pas
être confondue avec une restriction d'exécution effectivement appliquée.

> Si l'assistant indique que les données sont vides et soupçonne une session expirée,
> relancez `telecom-agent login` comme il le propose, puis reposez votre question.

---

## 7. Changer de langue : en / fr / zh

Le premier choix de langue précède la vérification des instances (§2.1). La préférence
est enregistrée pour l'instance sélectionnée ; annuler la vérification ne l'écrit pas
dans l'ancienne installation.

Au premier lancement de la configuration interactive, le choix de la langue est
demandé en anglais :

```text
Welcome to Telecom Agent!
Please choose your preferred language:

1. 简体中文
2. English
3. Français

Enter 1, 2 or 3 [2]:
```

Saisissez `1`, `2` ou `3` pour continuer ; appuyer directement sur Entrée choisit
l'anglais. Ce choix est enregistré et n'a pas à être répété à chaque lancement.
L'assistant de configuration, le terminal, le Web, les bots et les messages proactifs
partagent cette préférence. Pour changer de langue durablement, exécutez
`telecom-agent web` et utilisez la liste déroulante de langue dans la barre latérale.
Pour modifier uniquement la langue d'une commande, utilisez :

```bash
telecom-agent --lang zh ddl       # Change la langue pour cette exécution uniquement
```

`--lang` ne modifie pas la préférence enregistrée. La configuration automatisée
(`--yes`), les tâches d'arrière-plan et les entrées par pipeline n'attendent pas
de sélection de langue. Les noms de cours et de devoirs, le corps des e-mails,
les commandes et les noms de modèles restent dans leur langue d'origine.
Les pages de connexion des établissements et les journaux de téléchargement de
logiciels tiers tels que pip ou Playwright ne sont pas traduits par l'application.
Les messages d'installation affichés avant le choix de la langue peuvent encore
être en anglais.

---

## 8. Bots

Les deux bots maintenus sont **Telegram** et **WeChat** ; les intégrations Feishu
et QQ ont été retirées du service. Les bots peuvent consulter les données du campus
et utiliser les outils partagés. L'exécution de code Python arbitraire nécessite
une confirmation dans la CLI interactive et n'est pas disponible depuis les bots.

```bash
telecom-agent telegram-bot        # Lance le bot Telegram (interrogation longue)
telecom-agent wechat-bot          # Lance le bot WeChat (connexion par QR code dans le terminal)
```
Pour les configurer, demandez « Connecter Telegram » ou « Connecter WeChat » dans
la conversation. L'assistant vous guide pour obtenir un jeton ou scanner un QR code.
Pour les maintenir actifs en arrière-plan, installez les services avec
`telecom-agent install-daemons`.

> **Dépendances** : les bots sont facultatifs et leurs bibliothèques ne font pas partie
> de l'installation minimale. Telegram nécessite `pytelegrambotapi` et WeChat
> `qrcode[pil]`. Si un module manque au démarrage ou si les messages ne partent pas,
> ajoutez-les manuellement : `pip install pytelegrambotapi qrcode[pil]`.
> L'envoi des bilans quotidiens (§9) nécessite lui aussi `pytelegrambotapi`.

---

## 9. Autres commandes

| Commande | Fonction |
|---|---|
| `telecom-agent doctor` | Afficher les chemins des données d'exécution et l'état de la configuration ; premier réflexe en cas de problème |
| `telecom-agent setup` | Choisir une instance si nécessaire, configurer comptes/modèle/navigateur, consulter les capacités et confirmer chaque service d'arrière-plan |
| `telecom-agent setup --school` / `telecom-agent setup --email` | Configurer un établissement ou une boîte mail de façon ciblée ; voir §3.2 |
| `telecom-agent daily-report` | Générer et envoyer sur Telegram un bilan quotidien des études (`--test` l'affiche seulement ; `--type morning\|noon\|evening`) |
| `telecom-agent remind-check` | Vérifier les rappels une fois ; `--test` prévisualise sans envoi ni consommation d'état, `--list` affiche l'état des rappels enregistrés |
| `telecom-agent care-check` | Effectuer une vérification d'accompagnement proactif selon le profil utilisateur et les échéances du jour, avec envoi sur Telegram ; programmation ci-dessous |
| `telecom-agent email-watcher` | Surveiller en continu la boîte mail (z.imt.fr, en lecture seule) et signaler les nouveaux e-mails sur Telegram (`--once` effectue une seule vérification ; programmation ci-dessous) |
| `telecom-agent install-daemons` | Demander l'installation de services pour cette instance, sélectionnés avec `--services`, selon les limites de plateforme ci-dessous |
| `telecom-agent web` | Interface locale sur le port de l'instance ; ancien port par défaut : 7860 |
| `telecom-agent update` | Exécuter `git pull --ff-only`, puis réinstaller en conservant le rattachement ; s'arrêter si la récupération échoue, sans rebase automatique |
| `telecom-agent mcp` | Démarrer le serveur MCP, qui expose get_ddls / get_schedule à d'autres agents IA |
| `telecom-agent add-mcp-server` / `add-skill` / `list-skills` / `manage-skill` | Ajouter et gérer des outils et des compétences |

### 9.1 Horaire des rappels et réception

Le `start` et l'éventuel `end` d'un rappel personnel sont les heures de notification,
sans avance de 30 minutes. Une heure sans décalage explicite utilise Europe/Paris.
La vérification a normalement lieu toutes les 60 secondes : un rappel peut partir
à l'heure prévue et jusqu'à **cinq minutes de retard incluses**. Après une veille
ou un arrêt plus long, il n'est pas envoyé rétrospectivement ; il reste enregistré
et `--list` signale le délai dépassé. L'alerte distincte de devoir non rendu reste
déclenchée **avant** l'échéance, dans une fenêtre de cinq minutes par défaut.

```bash
telecom-agent remind-check --test
telecom-agent remind-check --list
```

`--test` n'envoie aucune notification, n'ouvre aucune page de rendu et ne consomme
pas l'état des notifications. Les vérifications normales respectent les annulations,
isolent les instances et évitent les doublons entre vérifications simultanées.
Un échec n'est pas enregistré comme un succès ; un nouvel essai n'est possible que
dans la fenêtre de retard. Les canaux sont le bureau et Telegram lorsqu'il est
configuré ; **les rappels programmés WeChat ne sont pas raccordés**.

L'acceptation par au moins un service empêche de répéter cet événement ; elle ne
prouve ni l'affichage, ni la réception, ni le succès de tous les canaux. Un arrêt
brutal entre l'acceptation et l'enregistrement de l'état peut encore créer un doublon.
L'affichage natif Windows **n'a pas été vérifié manuellement**. Une tâche terminée
avec succès n'est ni un accusé de réception ni une garantie pour une alerte importante.

### 9.2 Services d'arrière-plan et limites de reprise

L'assistant présente des vérifications passives et demande confirmation pour chaque
service. Enregistrer des identifiants n'installe pas tous les services.
`install-daemons` est une commande de modification, pas une vérification d'état :
`telecom-agent install-daemons --services remind-check` demande seulement les rappels.
Sans `--services`, l'ensemble par défaut éligible est demandé.
**Les services non sélectionnés ne sont ni supprimés ni désactivés**, même s'ils existent déjà.

| Plateforme/backend | Prise en charge des instances gérées |
|---|---|
| Planificateur de tâches Windows | Noms propres à l'instance et chemins explicites ; confirmation par service avant sauvegarde et désactivation de l'ancienne tâche sélectionnée |
| Linux systemd / macOS launchd | Nouvelles définitions propres aux instances prises en charge ; remplacement/reprise de tâches existantes refusé avec `replacement_unsupported`, sans les modifier |
| Windows psmux | Instances gérées non prises en charge ; ne pas l'utiliser comme solution de reprise |

La reprise Windows conserve les sauvegardes des anciennes définitions et ne supprime
ni l'ancien dossier source ni les données. Un refus d'accès ou une propriété incertaine
bloquent le remplacement. Si l'assistant signale des tâches encore à traiter,
**gardez l'ancien dossier** jusqu'à résolution de leurs dépendances : une tâche ignorée
peut encore l'utiliser. Les conditions de session, de connexion et d'alimentation
peuvent empêcher l'exécution malgré la présence d'une définition.

**Consoles noires récurrentes sous Windows :** les tâches de fond utilisent
désormais le `pythonw.exe` de cette installation. Une mise à jour du code ne
réécrit pas les actions des tâches existantes. Dans l'installation concernée,
lancez `telecom-agent setup` et confirmez la réparation du lancement sans fenêtre
proposée pour chaque service existant. Pour limiter la sélection aux rappels,
utilisez `telecom-agent setup --services remind-check`. Les définitions sont
sauvegardées ; les horaires et l'état activé/désactivé sont conservés. Un refus
laisse la tâche inchangée. Si `pythonw.exe` manque, aucune tâche n'est modifiée et
aucune console n'est utilisée en remplacement. Il n'est pas nécessaire de créer
une nouvelle instance.

> **Bilans programmés** : sélectionnez les services de bilan pour enregistrer les
> tâches quotidiennes : morning à **08:00**, noon à **12:00** et evening à
> **22:00**. L'heure de evening peut être modifiée avec `--daily-report-time HH:MM`.
> Ces horaires suivent le **fuseau horaire local de la machine d'exécution**, tandis
> que les dates et les emplois du temps d'aujourd'hui et de demain figurant dans
> le **contenu** du bilan sont calculés selon le **fuseau horaire de Paris**.
> Les bilans sont envoyés uniquement sur Telegram ; ils sont automatiquement ignorés
> si Telegram n'est pas configuré ou si `pytelegrambotapi` n'est pas installé.
> Avant l'installation des services, seul un appel manuel à `telecom-agent daily-report`
> permet de déclencher un bilan.

> **Accompagnement proactif programmé** : sélectionnez explicitement dans l'assistant
> les tâches quotidiennes care-morning à **08:00** et care-evening à
> **22:00**. Elles envoient sur Telegram des messages d'accompagnement fondés sur le
> profil utilisateur (humeur, rythme de vie et événements récents) et les échéances
> du jour. Ces messages passent exclusivement par Telegram. Avec
> `telegram_enabled=false`, ces tâches sont ignorées, comme le bot Telegram.
> Exclure ces tâches avec `--services` évite leur nouvelle installation, mais
> n'arrête pas les tâches existantes.

> **Surveillance des e-mails** : sélectionnez email-watcher pour installer ce service
> **permanent**. Comme pour les bots, le démarrage dépend de la plateforme et de la
> session utilisateur. Toutes les 60 secondes, il se connecte à z.imt.fr en IMAP **en lecture
> seule** pour rechercher les nouveaux e-mails, puis transmet sur Telegram
> l'expéditeur, l'objet, l'heure et un aperçu du corps du message. Il ne fait que lire :
> il n'envoie, ne supprime et ne marque jamais de message. Les identifiants
> `EMAIL_USERNAME/PASSWORD` (ou `SCHOOL_TELECOM_PARIS_*`) et ceux de Telegram sont
> nécessaires ; s'ils manquent, la surveillance est ignorée silencieusement.
> Elle utilise uniquement Telegram et est également ignorée avec
> `telegram_enabled=false`. Exclure `email-watcher` avec `--services` évite une nouvelle
> installation, sans modifier un service existant. **Confidentialité** : l'objet et l'aperçu du corps des e-mails sont
> ajoutés à l'historique de conversation Telegram, sur des serveurs tiers.
> Localement, le fichier d'état `email_watcher_state.json` ne contient que des UID
> numériques et des horodatages, sans contenu d'e-mail. Le programme écrit avec
> `print` une seule ligne contenant les 30 premiers caractères de l'objet, sans
> corps ni expéditeur. Sous Windows, le Planificateur de tâches utilise `pythonw.exe` :
> cette sortie est ignorée et n'est pas enregistrée sur disque. Seuls systemd et
> launchd l'enregistrent dans `logs/email_watcher.*.log`.

---

## 10. Dépannage

- **La nouvelle version indique toujours qu'aucun établissement n'est activé** :
  après une mise à jour avec `git pull` vers une version intégrant la correction
  de l'assistant de configuration du campus, puis une réinstallation si nécessaire,
  exécutez `telecom-agent setup`. Si l'ancienne configuration ne contient pas `schools`,
  l'assistant ajoute les établissements par défaut en conservant la langue et les
  autres paramètres. Une mise à jour conserve l'instance sélectionnée ; un nouveau
  clone suit le choix du §2.1, sans partager ni réinitialiser automatiquement les
  anciens paramètres. Si vous aviez explicitement enregistré une liste
  vide ou désactivé des établissements, l'assistant standard ne les réactive pas
  automatiquement : lancez `telecom-agent setup --school`, choisissez Télécom Paris
  et suivez les indications. Ne remplacez pas votre configuration par le fichier
  d'exemple et ne supprimez pas l'ancienne configuration pour « réinstaller ».
- **Ajouter une boîte mail ou modifier un compte de campus après la configuration** :
  utilisez les commandes ciblées du §3.2, sans reprendre la configuration du modèle.
- **La mauvaise copie répond ou un rappel manque** : lancez `doctor` depuis le
  `.venv` de l'installation voulue (§2.1), puis demandez `check_setup` et les détails
  de la capacité de rappel. Comparez les chemins, la propriété des tâches et la
  fenêtre de cinq minutes (§9.1). Un rappel enregistré ou accepté n'est pas une preuve de réception.
- **`ddl` ne renvoie rien ou demande une connexion** : le jeton Moodle a probablement
  expiré ou n'a pas été récupéré lors de la dernière connexion. Relancez
  `telecom-agent login --school telecom-paris` et vérifiez le message indiquant
  que le jeton est défini.
- **`schedule` / `grades` signalent une absence d'authentification** : les cookies
  SynapseS ont expiré ; relancez également `login`.
- **La connexion reste bloquée ou le formulaire de connexion est introuvable** :
  la page SSO de l'établissement a peut-être changé, ou il faut d'abord exécuter
  `python -m playwright install chromium`.
- **Caractères chinois ou accents français illisibles dans la console Windows,
  ou erreur d'encodage `gbk`** : l'outil force déjà stdout/stderr en UTF-8 au démarrage.
  Si le problème persiste, définissez `$env:PYTHONIOENCODING="utf-8"` dans PowerShell.
- **Version de `python` trop ancienne** : Python ≥ 3.10 est requis ; utilisez bien
  l'interpréteur de l'environnement `.venv` créé par le script d'installation.
- Ne commitez pas les configurations d'exécution, les fichiers de session ou les
  captures d'écran contenant des données personnelles. Les données d'exécution
  se trouvent par défaut hors du dépôt, et Git ignore aussi `.env` et `config.json` ;
  cela ne protège pas les fichiers copiés manuellement, renommés ou ajoutés de force.
  Avant de partager des captures ou des journaux, masquez les clés, mots de passe,
  jetons et données personnelles.

---

## 11. Périmètre actuel et limites connues

- **Seul telecom-paris est réellement intégré** : le SSO et les portails de
  polytechnique et des autres établissements ne sont pas encore pris en charge.
  Leurs comptes et boîtes mail peuvent être enregistrés séparément, mais restent
  désactivés en attendant l'intégration. Les requêtes réelles et les opérations
  sur plusieurs boîtes mail ne sont pas disponibles.
- **Périmètre des trois langues** : les messages de l'application et les réponses
  par défaut suivent la langue choisie ; les pages des établissements, les journaux
  tiers et les contenus d'origine restent inchangés.
- **Déconnectés, mais fichiers conservés** : bots Feishu / QQ, news_aggregator,
  client Overleaf, ancien assistant de devoirs Canvas et surveillance des actualités
  et de Shuiyuan. Le modèle de thèse SJTU est conservé tel quel, conformément
  aux règles existantes.
- **Disponibles une fois configurés/activés** : email-watcher, bilans quotidiens,
  rappels et accompagnement proactif. Rappels programmés sur bureau/Telegram, pas WeChat.
- **Limites de plateforme** : voir §9.2. Nouvelles définitions systemd/launchd prises
  en charge, mais reprise de tâches existantes refusée ; instances gérées non prises en charge par psmux.
- **Étendue des vérifications** : les tests automatisés couvrent la configuration
  et les contrats des interfaces du campus. Après cette phase de stabilisation,
  le parcours complet avec un compte réel, les interactions dans un navigateur Web
  et la livraison des messages par les bots doivent encore être validés séparément.
  L'affichage natif des notifications Windows n'a pas été vérifié manuellement ;
  l'acceptation par un service ou le succès d'une tâche ne confirme pas la réception.
- **CI existante** : le dépôt contient un workflow pytest sous Linux avec Python
  3.11 et 3.13 ; les résultats des exécutions distantes et la couverture Windows
  restent à vérifier.
- Travaux prévus : ajouter l'autorisation côté hôte pour les autres outils sensibles,
  valider les trois langues sur les services réels, scinder progressivement tools.py
  et intégrer davantage d'établissements. Si l'assistant de devoirs est réactivé,
  son ancienne source Canvas devra être remplacée par Moodle, et les notifications
  devront passer par Telegram.
