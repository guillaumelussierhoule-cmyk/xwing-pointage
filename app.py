import base64
import html
from datetime import datetime
from pathlib import Path

import gspread
import pandas as pd
import streamlit as st
from google.oauth2.service_account import Credentials

try:
    from streamlit_autorefresh import st_autorefresh
except Exception:
    st_autorefresh = None


# -----------------------------------
# App configuration
# -----------------------------------
st.set_page_config(
    page_title="Pointage Escadron",
    page_icon="🚀",
    layout="wide",
    initial_sidebar_state="collapsed",
)


# -----------------------------------
# Google Sheets
# -----------------------------------
@st.cache_resource
def connecter_google_sheet():
    """Connecte l'app Streamlit à Google Sheets en utilisant les secrets."""
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]

    credentials = Credentials.from_service_account_info(
        st.secrets["google_service_account"],
        scopes=scopes,
    )

    client = gspread.authorize(credentials)
    return client.open(st.secrets["google_sheet"]["sheet_name"])


def get_worksheet(sheet, nom_onglet):
    """Retourne un onglet. Si l'onglet n'existe pas, il est créé."""
    try:
        return sheet.worksheet(nom_onglet)
    except gspread.WorksheetNotFound:
        return sheet.add_worksheet(title=nom_onglet, rows=100, cols=30)


def charger_onglet(sheet, nom_onglet):
    """Lit un onglet Google Sheets et le transforme en DataFrame Pandas."""
    worksheet = get_worksheet(sheet, nom_onglet)
    data = worksheet.get_all_records()

    if not data:
        return pd.DataFrame()

    return pd.DataFrame(data)


def sauvegarder_onglet(sheet, nom_onglet, df):
    """Sauvegarde un DataFrame Pandas dans un onglet Google Sheets."""
    worksheet = get_worksheet(sheet, nom_onglet)

    df = df.copy().fillna("")
    valeurs = [df.columns.tolist()] + df.astype(str).values.tolist()

    worksheet.clear()
    if valeurs:
        worksheet.update(valeurs)


def charger_donnees_google_sheets(sheet):
    """Charge les données depuis Google Sheets vers st.session_state."""
    joueurs_df = charger_onglet(sheet, "joueurs")
    vaisseaux_df = charger_onglet(sheet, "vaisseaux")
    touches_df = charger_onglet(sheet, "touches")
    bonus_df = charger_onglet(sheet, "bonus")
    settings_df = charger_onglet(sheet, "settings")

    if not joueurs_df.empty:
        joueurs_df["Joueur"] = joueurs_df["Joueur"].astype(str).str.strip()
        joueurs_df = remplir_equipes_manquantes(joueurs_df)
        st.session_state.joueurs = joueurs_df

    if not vaisseaux_df.empty:
        if "Propriétaire" in vaisseaux_df.columns and "Joueurs" not in vaisseaux_df.columns:
            vaisseaux_df["Joueurs"] = vaisseaux_df["Propriétaire"]
        if "ID" in vaisseaux_df.columns and "Numéro" not in vaisseaux_df.columns:
            vaisseaux_df["Numéro"] = vaisseaux_df["ID"]

        st.session_state.vaisseaux = nettoyer_vaisseaux(vaisseaux_df)

    if not touches_df.empty:
        if "Vaisseau" in touches_df.columns:
            touches_df["Vaisseau"] = touches_df["Vaisseau"].astype(str).str.strip()
            touches_df = touches_df.set_index("Vaisseau")

        touches_df.index = touches_df.index.astype(str).str.strip()
        touches_df.columns = [str(col).strip() for col in touches_df.columns]

        for colonne in touches_df.columns:
            touches_df[colonne] = pd.to_numeric(
                touches_df[colonne],
                errors="coerce",
            ).fillna(0).astype(int)

        st.session_state.touches = touches_df

    if not bonus_df.empty and "Joueur" in bonus_df.columns:
        bonus_df["Joueur"] = bonus_df["Joueur"].astype(str).str.strip()

        st.session_state.bonus_points = dict(
            zip(
                bonus_df["Joueur"],
                pd.to_numeric(bonus_df.get("Bonus PV", 0), errors="coerce")
                .fillna(0)
                .astype(int),
            )
        )

        st.session_state.bonus_credits = dict(
            zip(
                bonus_df["Joueur"],
                pd.to_numeric(bonus_df.get("Bonus crédits", 0), errors="coerce")
                .fillna(0)
                .astype(int),
            )
        )

        st.session_state.bonus_xp = dict(
            zip(
                bonus_df["Joueur"],
                pd.to_numeric(bonus_df.get("Bonus XP", 0), errors="coerce")
                .fillna(0)
                .astype(int),
            )
        )

    if not settings_df.empty:
        try:
            valeur = settings_df.loc[
                settings_df["Paramètre"] == "devoiler_recompenses",
                "Valeur",
            ].iloc[0]
            st.session_state.devoiler_recompenses = str(valeur).lower() == "true"
        except Exception:
            pass

    st.session_state.derniere_lecture_google = datetime.now().strftime("%H:%M:%S")


def sauvegarder_donnees_google_sheets(sheet):
    """Sauvegarde les données actuelles de st.session_state vers Google Sheets."""
    sauvegarder_onglet(sheet, "joueurs", st.session_state.joueurs)
    sauvegarder_onglet(sheet, "vaisseaux", st.session_state.vaisseaux)

    touches_export = st.session_state.touches.copy()
    touches_export.index = touches_export.index.astype(str)
    touches_export.columns = [str(col) for col in touches_export.columns]
    touches_export.insert(0, "Vaisseau", touches_export.index)

    sauvegarder_onglet(sheet, "touches", touches_export.reset_index(drop=True))

    joueurs = joueurs_actuels()
    bonus_export = pd.DataFrame(
        {
            "Joueur": joueurs,
            "Bonus PV": [st.session_state.bonus_points.get(joueur, 0) for joueur in joueurs],
            "Bonus crédits": [st.session_state.bonus_credits.get(joueur, 0) for joueur in joueurs],
            "Bonus XP": [st.session_state.bonus_xp.get(joueur, 0) for joueur in joueurs],
        }
    )
    sauvegarder_onglet(sheet, "bonus", bonus_export)

    settings_export = pd.DataFrame(
        {
            "Paramètre": ["devoiler_recompenses"],
            "Valeur": [str(st.session_state.devoiler_recompenses)],
        }
    )
    sauvegarder_onglet(sheet, "settings", settings_export)

    st.session_state.derniere_sauvegarde_google = datetime.now().strftime("%H:%M:%S")


def sauvegarder_auto(message_succes="Sauvegardé dans Google Sheets."):
    """Sauvegarde automatique utilisée après chaque bouton Enregistrer du GM."""
    try:
        sheet = connecter_google_sheet()
        sauvegarder_donnees_google_sheets(sheet)
        st.success(message_succes)
        return True
    except Exception as e:
        st.warning("Changement gardé dans l'app, mais la sauvegarde Google Sheets a échoué.")
        st.caption("Vérifie les secrets Streamlit, le nom du Google Sheet et le partage avec le service account.")
        st.write(e)
        return False


# -----------------------------------
# Style and images
# -----------------------------------
def ajouter_background(image_path: str):
    """Ajoute un background si le fichier existe."""
    if not Path(image_path).exists():
        return

    image = Path(image_path).read_bytes()
    encoded = base64.b64encode(image).decode()

    st.markdown(
        f"""
        <style>
        .stApp {{
            background-image:
                linear-gradient(rgba(5, 8, 15, 0.72), rgba(5, 8, 15, 0.86)),
                url("data:image/png;base64,{encoded}");
            background-size: cover;
            background-position: center;
            background-attachment: fixed;
        }}
        [data-testid="stHeader"] {{ background: rgba(0, 0, 0, 0); }}
        [data-testid="stSidebar"] {{ background-color: rgba(10, 15, 25, 0.94); }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def appliquer_style_mobile():
    """CSS simple pour rendre l'app plus agréable sur téléphone."""
    st.markdown(
        """
        <style>
        html, body, [data-testid="stAppViewContainer"] {
            background-color: #050815;
            color: #F2F5FF;
        }
        .block-container {
            padding-top: 1rem;
            padding-bottom: 2rem;
            max-width: 1200px;
        }
        div.stButton > button {
            min-height: 2.7rem;
            border-radius: 0.8rem;
            font-weight: 800;
            border: 1px solid rgba(255,255,255,0.22);
        }
        [data-testid="stMetricValue"] {
            font-size: 1.25rem;
        }
        .mobile-card {
            border: 2px solid rgba(255,255,255,0.30);
            border-radius: 22px;
            padding: 18px 18px;
            margin-bottom: 16px;
            background: linear-gradient(145deg, rgba(22, 32, 54, 0.98), rgba(7, 11, 24, 0.97));
            box-shadow:
                0 16px 36px rgba(0,0,0,0.55),
                inset 0 1px 0 rgba(255,255,255,0.12);
        }
        [data-testid="stVerticalBlockBorderWrapper"] {
            border: 2px solid rgba(255,255,255,0.30) !important;
            border-radius: 22px !important;
            padding: 1rem !important;
            margin-bottom: 1rem !important;
            background: linear-gradient(145deg, rgba(22, 32, 54, 0.98), rgba(7, 11, 24, 0.97)) !important;
            box-shadow:
                0 16px 36px rgba(0,0,0,0.55),
                inset 0 1px 0 rgba(255,255,255,0.12) !important;
        }
        div[class*="st-key-pointage_card_"] {
            border: 2px solid rgba(255,255,255,0.34) !important;
            border-radius: 24px !important;
            padding: 1rem 1rem 1.15rem 1rem !important;
            margin-bottom: 1.25rem !important;
            background: linear-gradient(145deg, rgba(24, 36, 62, 0.99), rgba(8, 12, 26, 0.98)) !important;
            box-shadow:
                0 18px 42px rgba(0,0,0,0.62),
                0 0 0 1px rgba(255,255,255,0.04),
                inset 0 1px 0 rgba(255,255,255,0.14) !important;
        }
        div[class*="st-key-pointage_card_"] hr {
            border-color: rgba(255,255,255,0.18) !important;
        }
        .mobile-card-title {
            font-size: 1.1rem;
            font-weight: 900;
            margin-bottom: 4px;
        }
        .mobile-card-subtitle {
            opacity: 0.78;
            font-size: 0.88rem;
            margin-bottom: 10px;
        }
        .score-big {
            font-size: 1.55rem;
            font-weight: 900;
        }
        .small-muted {
            opacity: 0.72;
            font-size: 0.8rem;
        }
        .hit-value {
            text-align: center;
            font-size: 1.55rem;
            font-weight: 900;
            padding-top: 0.35rem;
        }
        .ship-label {
            font-size: 1.25rem;
            font-weight: 900;
            letter-spacing: 0.01em;
        }
        .ship-owner {
            opacity: 0.72;
            font-size: 0.8rem;
        }
        .rank-card {
            position: relative;
            border: 2px solid rgba(255,255,255,0.30);
            border-radius: 22px;
            padding: 16px 18px 18px 18px;
            margin-bottom: 16px;
            background: linear-gradient(145deg, rgba(22, 32, 54, 0.98), rgba(7, 11, 24, 0.97));
            box-shadow:
                0 16px 36px rgba(0,0,0,0.55),
                inset 0 1px 0 rgba(255,255,255,0.12);
        }
        .rank-card.leader {
            border: 3px solid rgba(255,255,255,0.58);
            background: linear-gradient(145deg, rgba(44, 59, 92, 0.99), rgba(10, 16, 34, 0.99));
            box-shadow:
                0 22px 52px rgba(0,0,0,0.72),
                0 0 0 2px rgba(255,255,255,0.10),
                inset 0 1px 0 rgba(255,255,255,0.18);
        }
        .rank-row {
            display: flex;
            align-items: center;
            gap: 12px;
            margin-bottom: 10px;
        }
        .rank-badge {
            min-width: 72px;
            text-align: center;
            padding: 8px 10px;
            border-radius: 16px;
            background: rgba(255,255,255,0.14);
            border: 1px solid rgba(255,255,255,0.28);
            font-size: 1.35rem;
            font-weight: 950;
            line-height: 1.05;
        }
        .rank-badge.leader {
            font-size: 1.6rem;
            background: rgba(255,255,255,0.22);
            border: 2px solid rgba(255,255,255,0.50);
        }
        .rank-label {
            opacity: 0.78;
            font-size: 0.72rem;
            text-transform: uppercase;
            letter-spacing: 0.08em;
            font-weight: 800;
        }
        .leader-banner {
            display: inline-block;
            margin-bottom: 8px;
            padding: 4px 10px;
            border-radius: 999px;
            background: rgba(255,255,255,0.18);
            border: 1px solid rgba(255,255,255,0.36);
            font-size: 0.8rem;
            font-weight: 900;
            letter-spacing: 0.05em;
        }
        .team-summary-note {
            opacity: 0.78;
            font-size: 0.85rem;
            margin-bottom: 0.75rem;
        }
        div[class*="st-key-hit_minus_"] button,
        div[class*="st-key-hit_plus_"] button,
        div[class*="st-key-bonus_minus_"] button,
        div[class*="st-key-bonus_plus_"] button {
            min-height: 2.1rem !important;
            height: 2.1rem !important;
            max-height: 2.1rem !important;
            padding: 0 !important;
            border-radius: 0.45rem !important;
            font-size: 1rem !important;
            line-height: 1rem !important;
        }
        @media (max-width: 700px) {
            .block-container { padding-left: 0.7rem; padding-right: 0.7rem; }
            h1 { font-size: 1.65rem !important; }
            h2 { font-size: 1.25rem !important; }
            h3 { font-size: 1.1rem !important; }

            /* Garde les contrôles de pointage sur une seule ligne sur téléphone. */
            div[class*="st-key-pointage_card_"] [data-testid="stHorizontalBlock"] {
                display: flex !important;
                flex-direction: row !important;
                flex-wrap: nowrap !important;
                align-items: center !important;
                gap: 0.35rem !important;
                width: 100% !important;
                overflow: visible !important;
            }
            div[class*="st-key-pointage_card_"] [data-testid="stHorizontalBlock"] > div,
            div[class*="st-key-pointage_card_"] [data-testid="column"] {
                min-width: 0 !important;
                width: auto !important;
                padding-left: 0 !important;
                padding-right: 0 !important;
            }
            div[class*="st-key-pointage_card_"] [data-testid="stHorizontalBlock"] > div:nth-child(1) {
                flex: 1 1 auto !important;
            }
            div[class*="st-key-pointage_card_"] [data-testid="stHorizontalBlock"] > div:nth-child(2),
            div[class*="st-key-pointage_card_"] [data-testid="stHorizontalBlock"] > div:nth-child(4) {
                flex: 0 0 2.35rem !important;
                max-width: 2.35rem !important;
            }
            div[class*="st-key-pointage_card_"] [data-testid="stHorizontalBlock"] > div:nth-child(3) {
                flex: 0 0 2.4rem !important;
                max-width: 2.4rem !important;
            }
            div[class*="st-key-pointage_card_"] div.stButton > button {
                min-height: 2.25rem !important;
                height: 2.25rem !important;
                width: 2.25rem !important;
                padding: 0 !important;
                border-radius: 0.55rem !important;
            }
            div[class*="st-key-pointage_card_"] .hit-value {
                font-size: 1.35rem !important;
                padding-top: 0 !important;
                line-height: 2.25rem !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def afficher_image_si_existe(image_path: str, location="main", **kwargs):
    """Affiche une image seulement si le fichier existe."""
    if Path(image_path).exists():
        if location == "sidebar":
            st.sidebar.image(image_path, **kwargs)
        else:
            st.image(image_path, **kwargs)


ajouter_background("images/background.png")
appliquer_style_mobile()


# -----------------------------------
# Reference tables
# -----------------------------------
VAISSEAUX = {
    "T-70 X-wing": {"cout": 9, "coque": 4, "boucliers": 3},
    "TIE/fo Fighter": {"cout": 6, "coque": 3, "boucliers": 1},
    "TIE/in Interceptor": {"cout": 8, "coque": 3, "boucliers": 0},
    "UT-60D U-wing": {"cout": 9, "coque": 5, "boucliers": 3},
    "YT-2400 Light Freighter": {"cout": 14, "coque": 6, "boucliers": 4},
    "Autre": {"cout": 0, "coque": 0, "boucliers": 0},
}

EQUIPES = list(range(1, 12))
COLONNE_ENVIRONNEMENT = "☄️ Environnement"

VAISSEAUX_PAR_DEFAUT = pd.DataFrame(
    {
        "Numéro": list("ABCDEFGHIJK"),
        "Joueurs": ["Joueur 1", "Joueur 2", "", "", "", "", "", "", "", "", ""],
        "Vaisseau": [
            "TIE/fo Fighter",
            "TIE/fo Fighter",
            "TIE/fo Fighter",
            "TIE/fo Fighter",
            "TIE/in Interceptor",
            "TIE/in Interceptor",
            "YT-2400 Light Freighter",
            "T-70 X-wing",
            "T-70 X-wing",
            "UT-60D U-wing",
            "Autre",
        ],
        "Coût": [6, 6, 6, 6, 8, 8, 14, 9, 9, 9, 0],
        "Chargement": [0] * 11,
        "Bonus": [0] * 11,
        "Coque": [3, 3, 3, 3, 3, 3, 6, 4, 4, 5, 0],
        "Boucliers": [1, 1, 1, 1, 0, 0, 4, 3, 3, 3, 0],
    }
)


# -----------------------------------
# Helper functions
# -----------------------------------
def calculer_force(cout: float, chargement: float, bonus: float) -> float:
    """Force = coût + chargement/5 + bonus."""
    return cout + (chargement / 5) + bonus


def calculer_valeur_marginale(force: float, coque: float, boucliers: float) -> float:
    """Valeur d'une touche."""
    points_de_vie = coque + boucliers
    if points_de_vie <= 0:
        return 0
    return force / points_de_vie


def nom_normalise(nom) -> str:
    """Nettoie un nom pour comparer plus facilement, même si le nom est un chiffre."""
    return str(nom).strip().lower()


def cle_streamlit(valeur) -> str:
    """Crée une clé simple pour les widgets et les conteneurs Streamlit."""
    texte = str(valeur).strip().lower()
    return "".join(car if car.isalnum() else "_" for car in texte).strip("_") or "item"


def trouver_colonne_joueur(df: pd.DataFrame, joueur):
    """Trouve la bonne colonne même si le joueur est entré comme nombre dans Sheets."""
    joueur_clean = nom_normalise(joueur)
    for colonne in df.columns:
        if nom_normalise(colonne) == joueur_clean:
            return colonne
    return None


def joueurs_actuels() -> list:
    """Retourne la liste des joueurs actifs, toujours comme texte."""
    if "joueurs" not in st.session_state or st.session_state.joueurs.empty:
        return []

    return (
        st.session_state.joueurs["Joueur"]
        .dropna()
        .astype(str)
        .str.strip()
        .loc[lambda s: s != ""]
        .tolist()
    )


def nettoyer_vaisseaux(df: pd.DataFrame) -> pd.DataFrame:
    """Nettoie les colonnes des vaisseaux et force les bons types."""
    df = df.copy().reindex(range(11))

    if "Numéro" not in df.columns:
        df["Numéro"] = list("ABCDEFGHIJK")
    else:
        df["Numéro"] = df["Numéro"].fillna("").astype(str).str.strip()
        df.loc[df["Numéro"] == "", "Numéro"] = pd.Series(list("ABCDEFGHIJK"))

    for col in ["Joueurs", "Vaisseau", "Coût", "Chargement", "Bonus", "Coque", "Boucliers"]:
        if col not in df.columns:
            df[col] = VAISSEAUX_PAR_DEFAUT[col]

    df["Numéro"] = list("ABCDEFGHIJK")
    df["Joueurs"] = df["Joueurs"].fillna("").astype(str).str.strip()
    df["Vaisseau"] = df["Vaisseau"].fillna("Autre").astype(str).str.strip()

    for col in ["Coût", "Chargement", "Bonus", "Coque", "Boucliers"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    return df[["Numéro", "Joueurs", "Vaisseau", "Coût", "Chargement", "Bonus", "Coque", "Boucliers"]]


def appliquer_stats_vaisseau(df: pd.DataFrame) -> pd.DataFrame:
    """Remplit les stats par défaut selon le type de vaisseau."""
    df = nettoyer_vaisseaux(df)

    for idx, row in df.iterrows():
        type_vaisseau = row.get("Vaisseau", "")
        if type_vaisseau not in VAISSEAUX:
            continue

        defaults = VAISSEAUX[type_vaisseau]
        df.at[idx, "Coût"] = defaults["cout"]
        df.at[idx, "Coque"] = defaults["coque"]
        df.at[idx, "Boucliers"] = defaults["boucliers"]

    return df


def remplir_equipes_manquantes(df: pd.DataFrame) -> pd.DataFrame:
    """Remplit les équipes manquantes. Les équipes vont de 1 à 11."""
    df = df.copy()

    if "Joueur" not in df.columns:
        df["Joueur"] = ""

    df["Joueur"] = df["Joueur"].fillna("").astype(str).str.strip()

    if "Équipe" not in df.columns:
        df["Équipe"] = None

    equipe_suivante = 1

    for idx, row in df.iterrows():
        joueur = row.get("Joueur", "")
        if pd.isna(joueur) or str(joueur).strip() == "":
            continue

        try:
            equipe = int(row.get("Équipe"))
        except (TypeError, ValueError):
            equipe = 0

        if equipe < 1 or equipe > 11:
            equipe = equipe_suivante

        df.at[idx, "Équipe"] = equipe
        equipe_suivante = min(equipe + 1, 11)

    df["Équipe"] = pd.to_numeric(df["Équipe"], errors="coerce").fillna(1).astype(int)
    df["Équipe"] = df["Équipe"].clip(lower=1, upper=11)

    return df[["Joueur", "Équipe"]]


def equipe_du_joueur(nom_joueur: str):
    """Retourne l'équipe d'un joueur."""
    joueurs_df = st.session_state.joueurs.copy()
    nom_clean = nom_normalise(nom_joueur)

    match = joueurs_df[joueurs_df["Joueur"].astype(str).apply(nom_normalise) == nom_clean]
    if match.empty:
        return None

    return match.iloc[0]["Équipe"]


def calculer_resume_forces_equipes() -> pd.DataFrame:
    """Calcule la force totale par équipe et liste les joueurs de chaque équipe."""
    joueurs_df = remplir_equipes_manquantes(st.session_state.joueurs.copy())
    vaisseaux_df = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())

    if joueurs_df.empty:
        return pd.DataFrame(columns=["Équipe", "Joueurs", "Force totale", "Vaisseaux assignés"])

    lignes = []

    for equipe in sorted(joueurs_df["Équipe"].dropna().astype(int).unique()):
        joueurs_equipe = joueurs_df.loc[
            joueurs_df["Équipe"].astype(int) == int(equipe),
            "Joueur",
        ].dropna().astype(str).str.strip()
        joueurs_equipe = [joueur for joueur in joueurs_equipe if joueur]

        force_totale = 0.0
        vaisseaux_assignes = []

        for _, ship_row in vaisseaux_df.iterrows():
            proprietaire = str(ship_row.get("Joueurs", "")).strip()
            if not proprietaire:
                continue

            equipe_proprietaire = equipe_du_joueur(proprietaire)
            if equipe_proprietaire is None or int(equipe_proprietaire) != int(equipe):
                continue

            cout = float(ship_row.get("Coût", 0) or 0)
            chargement = float(ship_row.get("Chargement", 0) or 0)
            bonus = float(ship_row.get("Bonus", 0) or 0)
            force_totale += calculer_force(cout, chargement, bonus)
            vaisseaux_assignes.append(str(ship_row.get("Numéro", "")).strip())

        lignes.append(
            {
                "Équipe": int(equipe),
                "Joueurs": ", ".join(joueurs_equipe),
                "Force totale": round(force_totale, 2),
                "Vaisseaux assignés": ", ".join(vaisseaux_assignes) if vaisseaux_assignes else "—",
            }
        )

    return pd.DataFrame(lignes).sort_values("Équipe")


def synchroniser_table_touches():
    """Synchronise les lignes/colonnes de touches avec les joueurs et vaisseaux actuels."""
    joueurs = joueurs_actuels()
    joueurs_avec_environnement = joueurs + [COLONNE_ENVIRONNEMENT]

    vaisseaux_df = st.session_state.vaisseaux.copy()
    vaisseaux_assignes = vaisseaux_df[
        vaisseaux_df["Joueurs"].notna() & (vaisseaux_df["Joueurs"].astype(str).str.strip() != "")
    ].copy()

    ids_vaisseaux = vaisseaux_assignes["Numéro"].astype(str).str.strip().tolist()

    touches = st.session_state.touches.copy()
    touches.index = touches.index.astype(str).str.strip()
    touches.columns = [str(col).strip() for col in touches.columns]

    touches = touches.reindex(index=ids_vaisseaux, columns=joueurs_avec_environnement, fill_value=0)

    for col in touches.columns:
        touches[col] = pd.to_numeric(touches[col], errors="coerce").fillna(0).astype(int)

    st.session_state.touches = touches
    return touches, vaisseaux_assignes


def ajuster_touche(ship_id, joueur, delta):
    """Ajoute ou enlève une touche, puis sauvegarde automatiquement."""
    synchroniser_table_touches()

    colonne = trouver_colonne_joueur(st.session_state.touches, joueur)
    if colonne is None:
        return

    valeur = int(st.session_state.touches.loc[ship_id, colonne])

    if nom_normalise(joueur) == nom_normalise(COLONNE_ENVIRONNEMENT):
        st.session_state.touches.loc[ship_id, colonne] = valeur + delta
    else:
        st.session_state.touches.loc[ship_id, colonne] = max(0, valeur + delta)

    sauvegarder_auto("Pointage sauvegardé dans Google Sheets.")
    st.rerun()


def ajuster_bonus(joueur, categorie, delta):
    """Ajoute ou enlève un bonus, puis sauvegarde automatiquement."""
    joueur = str(joueur).strip()

    if categorie == "pv":
        valeur = int(st.session_state.bonus_points.get(joueur, 0))
        st.session_state.bonus_points[joueur] = valeur + delta
        message = "Bonus PV sauvegardé dans Google Sheets."
    elif categorie == "credits":
        valeur = int(st.session_state.bonus_credits.get(joueur, 0))
        st.session_state.bonus_credits[joueur] = valeur + delta
        message = "Bonus crédits sauvegardé dans Google Sheets."
    elif categorie == "xp":
        valeur = int(st.session_state.bonus_xp.get(joueur, 0))
        st.session_state.bonus_xp[joueur] = valeur + delta
        message = "Bonus XP sauvegardé dans Google Sheets."
    else:
        return

    sauvegarder_auto(message)
    st.rerun()


def afficher_controle_bonus(joueur, etiquette, categorie, valeur):
    """Affiche un contrôle + / - pour un bonus."""
    cle = cle_streamlit(f"{categorie}_{joueur}")
    cols = st.columns([3.0, 0.55, 0.65, 0.55])
    cols[0].markdown(f"**{etiquette}**")

    if cols[1].button("−", key=f"bonus_minus_{cle}", use_container_width=True):
        ajuster_bonus(joueur, categorie, -1)

    cols[2].markdown(f"<div class='hit-value'>{int(valeur)}</div>", unsafe_allow_html=True)

    if cols[3].button("+", key=f"bonus_plus_{cle}", use_container_width=True):
        ajuster_bonus(joueur, categorie, 1)


def calculer_resultats():
    """Calcule le classement et les valeurs marginales."""
    joueurs_df = remplir_equipes_manquantes(st.session_state.joueurs.copy())
    vaisseaux_df = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())
    touches_df = st.session_state.touches.copy()

    touches_df.index = touches_df.index.astype(str).str.strip()
    touches_df.columns = [str(col).strip() for col in touches_df.columns]

    resultats = []

    for _, joueur_row in joueurs_df.iterrows():
        joueur = str(joueur_row["Joueur"]).strip()
        equipe = joueur_row["Équipe"]

        if joueur == "":
            continue

        joueur_clean = nom_normalise(joueur)
        force_totale = 0
        points_attaque = 0
        dommages_recus = 0

        for _, ship_row in vaisseaux_df.iterrows():
            ship_id = str(ship_row.get("Numéro", "")).strip()
            proprietaire = str(ship_row.get("Joueurs", "")).strip()

            chargement = float(ship_row.get("Chargement", 0) or 0)
            bonus = float(ship_row.get("Bonus", 0) or 0)
            cout = float(ship_row.get("Coût", 0) or 0)
            coque = float(ship_row.get("Coque", 0) or 0)
            boucliers = float(ship_row.get("Boucliers", 0) or 0)

            force = calculer_force(cout, chargement, bonus)
            valeur_marginale = calculer_valeur_marginale(force, coque, boucliers)

            if nom_normalise(proprietaire) == joueur_clean:
                force_totale += force
                if ship_id in touches_df.index:
                    touches_contre_ce_vaisseau = pd.to_numeric(
                        touches_df.loc[ship_id], errors="coerce"
                    ).fillna(0).sum()
                    dommages_recus += touches_contre_ce_vaisseau * valeur_marginale

            colonne_joueur = trouver_colonne_joueur(touches_df, joueur)
            if ship_id in touches_df.index and colonne_joueur is not None:
                touches_causees = int(touches_df.loc[ship_id, colonne_joueur])
                points_attaque += touches_causees * valeur_marginale

        bonus_points = int(st.session_state.bonus_points.get(joueur, 0))
        bonus_credits = int(st.session_state.bonus_credits.get(joueur, 0))
        bonus_xp = int(st.session_state.bonus_xp.get(joueur, 0))

        points_victoire_individuels = points_attaque - dommages_recus + bonus_points

        resultats.append(
            {
                "Joueur": joueur,
                "Équipe": equipe,
                "Force totale": round(force_totale, 2),
                "Points d'attaque": round(points_attaque, 2),
                "Dommages reçus": round(dommages_recus, 2),
                "Bonus PV": bonus_points,
                "Bonus crédits": bonus_credits,
                "Bonus XP": bonus_xp,
                "Points de victoire individuels": round(points_victoire_individuels, 2),
            }
        )

    resultats_df = pd.DataFrame(resultats)

    if not resultats_df.empty:
        resultats_df["Points de victoire d'équipe"] = resultats_df.groupby("Équipe")[
            "Points de victoire individuels"
        ].transform("sum")

        resultats_df = resultats_df.sort_values("Points de victoire d'équipe", ascending=False)

        resultats_df["Rang"] = resultats_df["Points de victoire d'équipe"].rank(
            method="min",
            ascending=False,
        ).astype(int)

        credits_par_rang = {1: 8, 2: 7, 3: 6, 4: 5, 5: 4}

        resultats_df["Crédits"] = resultats_df["Rang"].apply(lambda r: credits_par_rang.get(r, 3)) + resultats_df[
            "Bonus crédits"
        ]

        resultats_df["XP"] = resultats_df["Points d'attaque"].round(0).astype(int) + resultats_df["Bonus XP"]

    valeurs_marginales = []

    for _, ship_row in vaisseaux_df.iterrows():
        proprietaire = str(ship_row.get("Joueurs", "")).strip()
        if proprietaire == "":
            continue

        ship_id = str(ship_row.get("Numéro", "")).strip()

        cout = float(ship_row.get("Coût", 0) or 0)
        chargement = float(ship_row.get("Chargement", 0) or 0)
        bonus = float(ship_row.get("Bonus", 0) or 0)
        coque = float(ship_row.get("Coque", 0) or 0)
        boucliers = float(ship_row.get("Boucliers", 0) or 0)

        force = calculer_force(cout, chargement, bonus)
        valeur_marginale = calculer_valeur_marginale(force, coque, boucliers)
        points_de_vie_total = coque + boucliers

        if ship_id in touches_df.index:
            touches_recues = pd.to_numeric(touches_df.loc[ship_id], errors="coerce").fillna(0).sum()
        else:
            touches_recues = 0

        touches_recues_effectives = max(0, touches_recues)

        if points_de_vie_total > 0:
            morts = int(touches_recues_effectives // points_de_vie_total)
            vie_actuelle = points_de_vie_total - (touches_recues_effectives % points_de_vie_total)
            if (
                vie_actuelle == points_de_vie_total
                and touches_recues_effectives > 0
                and touches_recues_effectives % points_de_vie_total == 0
            ):
                vie_actuelle = points_de_vie_total
        else:
            morts = 0
            vie_actuelle = 0

        valeurs_marginales.append(
            {
                "Vaisseau": ship_id,
                "Joueur": proprietaire,
                "Type": ship_row.get("Vaisseau", ""),
                "Morts": morts,
                "Vie actuelle": int(vie_actuelle),
                "Valeur par touche": round(valeur_marginale, 2),
            }
        )

    return resultats_df, pd.DataFrame(valeurs_marginales)


# -----------------------------------
# Session state
# -----------------------------------
if "joueurs" not in st.session_state:
    st.session_state.joueurs = pd.DataFrame({"Joueur": ["Joueur 1", "Joueur 2"], "Équipe": [1, 2]})

if "vaisseaux" not in st.session_state:
    st.session_state.vaisseaux = VAISSEAUX_PAR_DEFAUT.copy()

if "touches" not in st.session_state:
    st.session_state.touches = pd.DataFrame(
        0,
        index=list("ABCDEFGHIJK"),
        columns=["Joueur 1", "Joueur 2", COLONNE_ENVIRONNEMENT],
    )

if "bonus_points" not in st.session_state:
    st.session_state.bonus_points = {"Joueur 1": 0, "Joueur 2": 0}

if "bonus_credits" not in st.session_state:
    st.session_state.bonus_credits = {"Joueur 1": 0, "Joueur 2": 0}

if "bonus_xp" not in st.session_state:
    st.session_state.bonus_xp = {"Joueur 1": 0, "Joueur 2": 0}

if "devoiler_recompenses" not in st.session_state:
    st.session_state.devoiler_recompenses = False

if "derniere_sauvegarde_google" not in st.session_state:
    st.session_state.derniere_sauvegarde_google = "Jamais"

if "derniere_lecture_google" not in st.session_state:
    st.session_state.derniere_lecture_google = "Jamais"

if "gm_authentifie" not in st.session_state:
    st.session_state.gm_authentifie = False

st.session_state.joueurs = remplir_equipes_manquantes(st.session_state.joueurs)
st.session_state.vaisseaux = nettoyer_vaisseaux(st.session_state.vaisseaux)
synchroniser_table_touches()


# -----------------------------------
# Header and sidebar
# -----------------------------------
afficher_image_si_existe("images/logo.png", location="sidebar", use_container_width=True)

st.title("Pointage Escadron")

mode = st.sidebar.radio("Mode", ["Joueur", "Maître de jeu"], index=0)

if mode == "Maître de jeu":
    pages_disponibles = [
        "Préparation de jeu",
        "Pointage",
        "Tableau de classement",
    ]
else:
    pages_disponibles = ["Tableau de classement"]

page = st.sidebar.radio("Menu", pages_disponibles)

st.sidebar.divider()
st.sidebar.caption(f"Dernière lecture Google : {st.session_state.derniere_lecture_google}")
st.sidebar.caption(f"Dernière sauvegarde Google : {st.session_state.derniere_sauvegarde_google}")

sheet = None

if mode == "Joueur":
    st.sidebar.info("Mode lecture seulement : le classement se rafraîchit automatiquement chaque minute.")

    if st_autorefresh is not None:
        st_autorefresh(interval=60000, key="refresh_joueur")
    else:
        st.sidebar.warning("Auto-refresh non actif. Ajoute streamlit-autorefresh dans requirements.txt.")

    try:
        sheet = connecter_google_sheet()
        charger_donnees_google_sheets(sheet)
    except Exception as e:
        st.sidebar.error("Connexion Google Sheets impossible.")
        st.sidebar.caption("Vérifie les secrets Streamlit, le nom du Google Sheet et le partage avec le service account.")
        st.sidebar.write(e)

    if st.sidebar.button("Rafraîchir maintenant"):
        try:
            sheet = connecter_google_sheet()
            charger_donnees_google_sheets(sheet)
            st.rerun()
        except Exception as e:
            st.sidebar.error("Rafraîchissement impossible.")
            st.sidebar.write(e)

else:
    st.sidebar.warning("Mode maître de jeu : accès protégé par mot de passe.")

    if not st.session_state.gm_authentifie:
        with st.sidebar.form("form_mot_de_passe_gm"):
            mot_de_passe = st.text_input("Mot de passe maître de jeu", type="password")
            deverrouiller = st.form_submit_button("Déverrouiller")

        if deverrouiller:
            if mot_de_passe == st.secrets["app"]["gm_password"]:
                st.session_state.gm_authentifie = True
                st.rerun()
            else:
                st.sidebar.error("Mot de passe incorrect.")

        st.error("Accès maître de jeu verrouillé. Entre le mot de passe dans la barre de gauche, puis clique sur Déverrouiller.")
        st.info("Astuce : les joueurs peuvent utiliser le mode Joueur pour voir le classement.")
        st.stop()

    st.sidebar.success("Accès maître de jeu autorisé.")

    if st.sidebar.button("Verrouiller le mode maître de jeu"):
        st.session_state.gm_authentifie = False
        st.rerun()

    st.sidebar.warning("Un seul maître de jeu devrait modifier le pointage à la fois.")

    try:
        sheet = connecter_google_sheet()

        if st.sidebar.button("Charger depuis Google Sheets"):
            charger_donnees_google_sheets(sheet)
            st.sidebar.success("Données chargées.")
            st.rerun()

        if st.sidebar.button("Sauvegarder vers Google Sheets"):
            sauvegarder_donnees_google_sheets(sheet)
            st.sidebar.success("Données sauvegardées.")

    except Exception as e:
        st.sidebar.error("Connexion Google Sheets impossible.")
        st.sidebar.caption("Vérifie les secrets Streamlit, le nom du Google Sheet et le partage avec le service account.")
        st.sidebar.write(e)


# -----------------------------------
# Page 1: Préparation de jeu
# -----------------------------------
if page == "Préparation de jeu":
    st.header("Préparation de jeu")

    st.subheader("Joueurs")
    st.write("Entre les joueurs et choisis leur équipe. Les équipes sont numérotées de 1 à 11.")

    joueurs_base = remplir_equipes_manquantes(st.session_state.joueurs)

    with st.form("form_joueurs"):
        joueurs_temp = st.data_editor(
            joueurs_base,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            column_config={
                "Joueur": st.column_config.TextColumn("Joueur", required=True),
                "Équipe": st.column_config.NumberColumn(
                    "Équipe",
                    min_value=1,
                    max_value=11,
                    step=1,
                    required=True,
                ),
            },
            key="joueurs_editor",
        )

        enregistrer_joueurs = st.form_submit_button("Enregistrer les joueurs")

    if enregistrer_joueurs:
        st.session_state.joueurs = remplir_equipes_manquantes(joueurs_temp)
        synchroniser_table_touches()
        sauvegarder_auto("Joueurs enregistrés et sauvegardés dans Google Sheets.")

    st.divider()

    st.subheader("Vaisseaux")
    st.write("Le tableau est fixe de A à K. Choisis le joueur dans la liste, puis ajuste chaque vaisseau au besoin.")

    joueurs_options = [""] + joueurs_actuels()
    vaisseaux_base = nettoyer_vaisseaux(st.session_state.vaisseaux)

    with st.form("form_vaisseaux"):
        vaisseaux_temp = st.data_editor(
            vaisseaux_base,
            num_rows="fixed",
            use_container_width=True,
            height=460,
            hide_index=True,
            column_config={
                "Numéro": st.column_config.TextColumn("Numéro", disabled=True),
                "Joueurs": st.column_config.SelectboxColumn("Joueurs", options=joueurs_options),
                "Vaisseau": st.column_config.SelectboxColumn("Vaisseau", options=list(VAISSEAUX.keys())),
                "Coût": st.column_config.NumberColumn("Coût", min_value=0, step=1),
                "Chargement": st.column_config.NumberColumn("Chargement", min_value=0, step=1),
                "Bonus": st.column_config.NumberColumn("Bonus", step=1),
                "Coque": st.column_config.NumberColumn("Coque", min_value=0, step=1),
                "Boucliers": st.column_config.NumberColumn("Boucliers", min_value=0, step=1),
            },
            key="vaisseaux_editor",
        )

        col1, col2 = st.columns(2)
        with col1:
            enregistrer_vaisseaux = st.form_submit_button("Enregistrer les vaisseaux")
        with col2:
            remplir_stats = st.form_submit_button("Remplir les stats par défaut")

    if enregistrer_vaisseaux:
        st.session_state.vaisseaux = nettoyer_vaisseaux(vaisseaux_temp)
        synchroniser_table_touches()
        sauvegarder_auto("Vaisseaux enregistrés et sauvegardés dans Google Sheets.")

    if remplir_stats:
        st.session_state.vaisseaux = appliquer_stats_vaisseau(vaisseaux_temp)
        synchroniser_table_touches()
        sauvegarder_auto("Stats par défaut ajoutées et sauvegardées dans Google Sheets.")

    st.divider()
    st.subheader("Résumé de force par équipe")
    st.markdown(
        "<div class='team-summary-note'>Ce tableau aide à voir rapidement si les équipes sont balancées avant de commencer.</div>",
        unsafe_allow_html=True,
    )

    resume_forces_df = calculer_resume_forces_equipes()

    if resume_forces_df.empty:
        st.info("Aucune équipe à afficher.")
    else:
        st.dataframe(
            resume_forces_df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Équipe": st.column_config.NumberColumn("Équipe", width="small"),
                "Joueurs": st.column_config.TextColumn("Joueurs", width="large"),
                "Force totale": st.column_config.NumberColumn("Force totale", width="small", format="%.2f"),
                "Vaisseaux assignés": st.column_config.TextColumn("Vaisseaux", width="medium"),
            },
        )


# -----------------------------------
# Page 2: Pointage
# -----------------------------------
elif page == "Pointage":
    st.header("Pointage")

    joueurs = joueurs_actuels()
    joueurs_avec_environnement = joueurs + [COLONNE_ENVIRONNEMENT]
    touches_actuelles, vaisseaux_assignes = synchroniser_table_touches()

    st.subheader("Touches et bonus")
    st.write(
        "Mode mobile : une carte par joueur. Utilise les boutons + et −. "
        "Les changements sont sauvegardés automatiquement dans Google Sheets."
    )

    if st.button("Réinitialiser le pointage", type="secondary"):
        st.session_state.touches.loc[:, :] = 0
        st.session_state.bonus_points = {joueur: 0 for joueur in joueurs}
        st.session_state.bonus_credits = {joueur: 0 for joueur in joueurs}
        st.session_state.bonus_xp = {joueur: 0 for joueur in joueurs}
        sauvegarder_auto("Pointage et bonus réinitialisés et sauvegardés dans Google Sheets.")
        st.rerun()

    if vaisseaux_assignes.empty:
        st.info("Aucun vaisseau assigné. Va dans Préparation de jeu et assigne au moins un vaisseau.")
    else:
        for attaquant in joueurs_avec_environnement:
            est_environnement = attaquant == COLONNE_ENVIRONNEMENT

            with st.container(border=True, key=f"pointage_card_{cle_streamlit(attaquant)}"):
                if est_environnement:
                    st.markdown(
                        "<div class='ship-label'>☄️ Environnement</div>"
                        "<div class='ship-owner'>Astéroïdes, obstacles et effets neutres</div>",
                        unsafe_allow_html=True,
                    )
                else:
                    equipe_attaquant = equipe_du_joueur(attaquant)
                    st.markdown(
                        f"<div class='ship-label'>{attaquant}</div>"
                        f"<div class='ship-owner'>Équipe : {equipe_attaquant}</div>",
                        unsafe_allow_html=True,
                    )

                st.markdown("**Touches infligées**")

                cible_affichee = False

                for _, ship_row in vaisseaux_assignes.iterrows():
                    ship_id = str(ship_row["Numéro"]).strip()
                    proprietaire = str(ship_row["Joueurs"]).strip()
                    type_vaisseau = str(ship_row.get("Vaisseau", "")).strip()
                    equipe_proprietaire = equipe_du_joueur(proprietaire)

                    meme_proprietaire = nom_normalise(attaquant) == nom_normalise(proprietaire)
                    meme_equipe = equipe_du_joueur(attaquant) == equipe_proprietaire

                    if est_environnement:
                        meme_proprietaire = False
                        meme_equipe = False

                    if meme_proprietaire or meme_equipe:
                        st.session_state.touches.loc[ship_id, attaquant] = 0
                        continue

                    cible_affichee = True
                    valeur_actuelle = int(touches_actuelles.loc[ship_id, attaquant])

                    cle_touche = cle_streamlit(f"{attaquant}_{ship_id}")
                    cols = st.columns([3.4, 0.55, 0.65, 0.55])
                    cols[0].markdown(
                        f"**{ship_id}** — {proprietaire}<br>"
                        f"<span class='small-muted'>{type_vaisseau}</span>",
                        unsafe_allow_html=True,
                    )

                    if cols[1].button("−", key=f"hit_minus_{cle_touche}", use_container_width=True):
                        ajuster_touche(ship_id, attaquant, -1)

                    cols[2].markdown(f"<div class='hit-value'>{valeur_actuelle}</div>", unsafe_allow_html=True)

                    if cols[3].button("+", key=f"hit_plus_{cle_touche}", use_container_width=True):
                        ajuster_touche(ship_id, attaquant, 1)

                if not cible_affichee:
                    st.caption("Aucune cible ennemie disponible pour ce joueur.")

                if not est_environnement:
                    st.divider()
                    st.markdown("**Bonus de mission**")

                    afficher_controle_bonus(
                        attaquant,
                        "Points victoire",
                        "pv",
                        st.session_state.bonus_points.get(attaquant, 0),
                    )
                    afficher_controle_bonus(
                        attaquant,
                        "Crédits",
                        "credits",
                        st.session_state.bonus_credits.get(attaquant, 0),
                    )
                    afficher_controle_bonus(
                        attaquant,
                        "XP",
                        "xp",
                        st.session_state.bonus_xp.get(attaquant, 0),
                    )
                else:
                    st.caption("Les bonus PV, crédits et XP ne s’appliquent pas à l’environnement.")


# -----------------------------------
# Page 3: Tableau de classement
# -----------------------------------
elif page == "Tableau de classement":
    st.header("Tableau de classement")

    resultats_df, valeurs_marginales_df = calculer_resultats()

    if resultats_df.empty:
        st.info("Aucun joueur à afficher.")
    else:
        st.subheader("Classement final")

        affichage_df = resultats_df[
            [
                "Joueur",
                "Équipe",
                "Points d'attaque",
                "Dommages reçus",
                "Points de victoire d'équipe",
                "Rang",
                "Crédits",
                "XP",
            ]
        ].copy()

        if not st.session_state.devoiler_recompenses:
            affichage_df["Crédits"] = "?"
            affichage_df["XP"] = "?"

        # Mobile-friendly cards with a clear rank badge
        for _, row in affichage_df.iterrows():
            credits = row["Crédits"]
            xp = row["XP"]
            rang = int(row["Rang"])
            est_leader = rang == 1
            classe_carte = "rank-card leader" if est_leader else "rank-card"
            classe_badge = "rank-badge leader" if est_leader else "rank-badge"
            etiquette_leader = "<div class='leader-banner'>🏆 EN TÊTE</div>" if est_leader else ""

            nom_joueur_html = html.escape(str(row["Joueur"]))
            credits_html = html.escape(str(credits))
            xp_html = html.escape(str(xp))
            equipe_html = html.escape(str(int(row["Équipe"])))

            # Important: this HTML is intentionally built without indented lines.
            # Indented multiline HTML can be interpreted by Markdown as a code block.
            carte_html = "".join([
                f'<div class="{classe_carte}">',
                etiquette_leader,
                '<div class="rank-row">',
                f'<div class="{classe_badge}">',
                '<div class="rank-label">Rang</div>',
                f'#{rang}',
                '</div>',
                '<div>',
                f'<div class="mobile-card-title">{nom_joueur_html}</div>',
                f'<div class="mobile-card-subtitle">Équipe {equipe_html}</div>',
                '</div>',
                '</div>',
                f'<div class="score-big">{row["Points de victoire d'équipe"]:.2f} pts équipe</div>',
                '<div class="small-muted">',
                f'Attaques infligées : {row["Points d'attaque"]:.2f}<br>',
                f'Dommages reçus : {row["Dommages reçus"]:.2f}<br>',
                f'Crédits : {credits_html} &nbsp; | &nbsp; XP : {xp_html}',
                '</div>',
                '</div>',
            ])

            st.markdown(carte_html, unsafe_allow_html=True)

        with st.expander("Voir le tableau détaillé"):
            styled_classement = (
                affichage_df.style.format(
                    {
                        "Points d'attaque": "{:.2f}",
                        "Dommages reçus": "{:.2f}",
                        "Points de victoire d'équipe": "{:.2f}",
                    }
                ).set_properties(
                    subset=["Joueur", "Rang"],
                    **{"font-weight": "900", "font-size": "1.15rem"},
                )
            )

            st.dataframe(
                styled_classement,
                use_container_width=True,
                hide_index=True,
                height=min(320, 38 + (len(affichage_df) + 1) * 36),
                column_config={
                    "Joueur": st.column_config.TextColumn("Joueur", width="small"),
                    "Équipe": st.column_config.NumberColumn("Équipe", width="small"),
                    "Points d'attaque": st.column_config.NumberColumn("Attaques", width="small"),
                    "Dommages reçus": st.column_config.NumberColumn("Dommages", width="small"),
                    "Points de victoire d'équipe": st.column_config.NumberColumn("Pts équipe", width="small"),
                    "Rang": st.column_config.NumberColumn("Rang", width="small"),
                    "Crédits": st.column_config.TextColumn("Crédits", width="small"),
                    "XP": st.column_config.TextColumn("XP", width="small"),
                },
            )

        if mode == "Maître de jeu":
            if st.button("Dévoiler / cacher les crédits et XP"):
                st.session_state.devoiler_recompenses = not st.session_state.devoiler_recompenses
                sauvegarder_auto("Réglage des récompenses sauvegardé dans Google Sheets.")
                st.rerun()

        st.subheader("Valeur marginale des vaisseaux assignés")

        if not valeurs_marginales_df.empty:
            st.dataframe(
                valeurs_marginales_df,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Vaisseau": st.column_config.TextColumn("Vaisseau", width="small"),
                    "Joueur": st.column_config.TextColumn("Joueur", width="small"),
                    "Type": st.column_config.TextColumn("Type", width="medium"),
                    "Morts": st.column_config.NumberColumn("Morts", width="small"),
                    "Vie actuelle": st.column_config.NumberColumn("Vie actuelle", width="small"),
                    "Valeur par touche": st.column_config.NumberColumn("Valeur/touche", width="small", format="%.2f"),
                },
            )
        else:
            st.info("Aucun vaisseau assigné à afficher.")
