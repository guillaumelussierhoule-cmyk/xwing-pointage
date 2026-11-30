import base64
import html
import json
import re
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


ONGLETS_PARTIE = ("joueurs", "vaisseaux", "touches", "bonus", "settings")


@st.cache_data(show_spinner=False)
def ids_onglets(id_feuille, _sheet):
    existants = {onglet.title: onglet.id for onglet in _sheet.worksheets()}
    for nom in ONGLETS_PARTIE:
        if nom not in existants:
            existants[nom] = _sheet.add_worksheet(title=nom, rows=100, cols=30).id
    return {nom: existants[nom] for nom in ONGLETS_PARTIE}


@st.cache_data(ttl=60, show_spinner=False)
def lire_partie(id_feuille, _sheet):
    try:
        ids_onglets(id_feuille, _sheet)
        plages = _sheet.values_batch_get([f"'{nom}'" for nom in ONGLETS_PARTIE])["valueRanges"]
    except gspread.exceptions.APIError as erreur:
        if erreur.response.status_code == 429:
            return None
        raise
    tables = []
    for plage in plages:
        lignes = plage.get("values", [])
        if not lignes:
            tables.append(pd.DataFrame())
            continue
        colonnes = lignes[0]
        tables.append(pd.DataFrame([r[:len(colonnes)] + [""] * max(0, len(colonnes)-len(r))
                                    for r in lignes[1:] if any(r)], columns=colonnes))
    return tables


def charger_donnees_google_sheets(sheet):
    tables = lire_partie(sheet.id, sheet)
    if tables is None:
        raise RuntimeError("Google Sheets a atteint sa limite de lectures. Réessaie dans une minute.")
    joueurs_df, vaisseaux_df, touches_df, bonus_df, settings_df = tables

    if not joueurs_df.empty:
        joueurs_df["Joueur"] = joueurs_df["Joueur"].astype(str).str.strip()

    if not vaisseaux_df.empty:
        st.session_state.vaisseaux = importer_flotte(vaisseaux_df, joueurs_df)
        st.session_state.revision += 1
        st.session_state.supplements = 0
    st.session_state.touches = pd.DataFrame()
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

    st.session_state.bonus_points = {}
    st.session_state.bonus_credits = {}
    st.session_state.bonus_xp = {}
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

    synchroniser_table_touches()
    st.session_state.derniere_lecture_google = datetime.now().strftime("%H:%M:%S")


def sauvegarder_donnees_google_sheets(sheet):
    """Sauvegarde les données actuelles de st.session_state vers Google Sheets."""
    proprietaires = flotte_active()[["Joueurs", "Équipe"]].drop_duplicates().rename(columns={"Joueurs": "Joueur"})

    touches_export = st.session_state.touches.copy()
    touches_export.index = touches_export.index.astype(str)
    touches_export.columns = [str(col) for col in touches_export.columns]
    touches_export.insert(0, "Vaisseau", touches_export.index)



    joueurs = joueurs_actuels()
    bonus_export = pd.DataFrame(
        {
            "Joueur": joueurs,
            "Bonus PV": [st.session_state.bonus_points.get(joueur, 0) for joueur in joueurs],
            "Bonus crédits": [st.session_state.bonus_credits.get(joueur, 0) for joueur in joueurs],
            "Bonus XP": [st.session_state.bonus_xp.get(joueur, 0) for joueur in joueurs],
        }
    )


    settings_export = pd.DataFrame(
        {
            "Paramètre": ["devoiler_recompenses"],
            "Valeur": [str(st.session_state.devoiler_recompenses)],
        }
    )
    ids = ids_onglets(sheet.id, sheet)
    requetes = []
    for nom, table in zip(ONGLETS_PARTIE, (proprietaires, st.session_state.vaisseaux,
                                           touches_export, bonus_export, settings_export)):
        lignes = [table.columns.tolist()] + table.fillna("").astype(str).values.tolist()
        requetes.append({"updateCells": {
            "range": {"sheetId": ids[nom]}, "fields": "userEnteredValue",
            "rows": [{"values": [{"userEnteredValue": {"stringValue": str(v)}} for v in ligne]}
                     for ligne in lignes],
        }})
    sheet.batch_update({"requests": requetes})
    lire_partie.clear(sheet.id, sheet)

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
        .target-ship-info {
            line-height: 1;
            margin: 0;
            padding: 0.05rem 0;
        }
        .target-ship-heading {
            font-size: 0.95rem;
            line-height: 1.05rem;
            margin: 0;
        }
        .target-ship-meta {
            opacity: 0.72;
            font-size: 0.8rem;
            line-height: 0.9rem;
            margin: 0;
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
        .health-summary {
            margin-top: 0.55rem;
            margin-bottom: 0.75rem;
            padding: 0.45rem 0.55rem;
            border: 1px solid rgba(255,255,255,0.16);
            border-radius: 12px;
            background: rgba(0,0,0,0.16);
            font-size: 0.74rem;
            line-height: 1.15rem;
            color: rgba(242,245,255,0.82);
        }
        .health-summary-title {
            font-size: 0.72rem;
            font-weight: 900;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: rgba(242,245,255,0.62);
            margin-bottom: 0.22rem;
        }
        .health-line {
            display: flex;
            justify-content: space-between;
            gap: 0.5rem;
            border-top: 1px solid rgba(255,255,255,0.08);
            padding-top: 0.2rem;
            margin-top: 0.2rem;
        }
        .health-line:first-of-type {
            border-top: 0;
            padding-top: 0;
            margin-top: 0;
        }
        .health-ship {
            font-weight: 850;
            color: rgba(242,245,255,0.92);
        }
        .health-value {
            white-space: nowrap;
            font-weight: 900;
            color: rgba(242,245,255,0.94);
        }
        .rank-card .health-summary {
            margin-top: 0.65rem;
            margin-bottom: 0;
            padding: 0.35rem 0.45rem;
            border-color: rgba(255,255,255,0.10);
            background: rgba(0,0,0,0.10);
            font-size: 0.68rem;
            line-height: 1.05rem;
            color: rgba(242,245,255,0.68);
        }
        .rank-card .health-summary-title {
            font-size: 0.64rem;
            color: rgba(242,245,255,0.48);
            margin-bottom: 0.12rem;
        }
        .rank-card .health-line {
            border-top-color: rgba(255,255,255,0.06);
            padding-top: 0.12rem;
            margin-top: 0.12rem;
        }
        .rank-card .health-ship,
        .rank-card .health-value {
            color: rgba(242,245,255,0.76);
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
        .rank-card .calcul-joueur {
            border-top: 1px solid #59657b; margin-top: .7rem; padding-top: .25rem;
            font-size: .82rem; line-height: 1.4; color: #e7ebf3; overflow-wrap: anywhere;
        }
        .calcul-joueur summary { cursor: pointer; padding: .45rem 0; font-weight: 650; }
        .calcul-joueur summary:focus-visible { outline: 2px solid #9fd6ff; outline-offset: 2px; }
        .calcul-bloc { border: 1px solid #48566b; border-radius: .45rem; margin: .25rem 0 .45rem; overflow: hidden; }
        .calcul-entete, .calcul-poste { display: flex; justify-content: space-between; gap: .6rem; padding: .18rem .55rem; }
        .calcul-entete { background: #253850; padding-block: .32rem; }
        .calcul-poste b { flex-shrink: 0; }
        .calcul-formule { border-top: 1px solid #48566b; padding: .28rem .55rem; font-weight: 650; }
        .calcul-touches { margin: 0 .55rem .4rem; }
        .calcul-touches ul { padding-left: 1.2rem; margin: .15rem 0 .4rem; }
        .calcul-touches li { font-size: inherit; }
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

        .prep-card-title {
            font-size: 1.2rem;
            font-weight: 900;
            margin-bottom: 0.25rem;
        }
        .prep-card-subtitle {
            opacity: 0.78;
            font-size: 0.85rem;
            margin-bottom: 0.65rem;
        }
        .ship-assignment-label {
            color: rgba(226, 232, 240, 0.82);
            font-size: 0.78rem;
            font-weight: 850;
            letter-spacing: 0.06em;
            margin-bottom: 0.35rem;
            text-transform: uppercase;
        }
        div[class*="st-key-prep_ship_assignment_"] {
            border: 1px solid rgba(96, 165, 250, 0.48);
            border-radius: 14px;
            padding: 0.7rem 0.75rem 0.8rem;
            margin: 0.35rem 0 0.7rem;
            background: linear-gradient(135deg, rgba(30, 64, 175, 0.20), rgba(15, 23, 42, 0.72));
            box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
        }
        div[class*="st-key-prep_ship_assignment_"] [data-baseweb="select"] > div {
            min-height: 2.8rem;
            border: 2px solid rgba(147, 197, 253, 0.62);
            border-radius: 10px;
            background: rgba(7, 11, 24, 0.82);
        }
        div[class*="st-key-prep_ship_assignment_"] [data-baseweb="select"] span {
            font-size: 1.02rem;
            font-weight: 850;
        }
        div[class*="st-key-prep_control_ship_type_"] {
            padding: 0.15rem 0;
            margin: 0 0 0.7rem;
        }
        div[class*="st-key-prep_control_ship_type_"] .toggle-value {
            color: #f5f3ff;
            font-size: 1rem;
            line-height: 1.15rem;
            padding-top: 0.3rem;
            white-space: normal;
        }
        .toggle-value {
            text-align: center;
            font-size: 1.05rem;
            font-weight: 900;
            padding-top: 0.35rem;
            min-height: 2rem;
        }
        .stat-value {
            text-align: center;
            font-size: 1.15rem;
            font-weight: 900;
            padding-top: 0.25rem;
        }
        .detail-box {
            border: 1px solid rgba(255,255,255,0.22);
            border-radius: 16px;
            padding: 12px;
            margin-top: 8px;
            margin-bottom: 12px;
            background: rgba(7, 11, 24, 0.64);
        }
        div[class*="st-key-prep_player_card_"],
        div[class*="st-key-prep_ship_card_"] {
            border: 2px solid rgba(255,255,255,0.30) !important;
            border-radius: 22px !important;
            padding: 1rem !important;
            margin-bottom: 1rem !important;
            background: linear-gradient(145deg, rgba(22, 32, 54, 0.98), rgba(7, 11, 24, 0.97)) !important;
            box-shadow:
                0 16px 36px rgba(0,0,0,0.55),
                inset 0 1px 0 rgba(255,255,255,0.12) !important;
        }
        div[class*="st-key-player_team_"] button,
        div[class*="st-key-ship_owner_"] button,
        div[class*="st-key-ship_type_"] button,
        div[class*="st-key-ship_stat_minus_"] button,
        div[class*="st-key-ship_stat_plus_"] button {
            min-height: 2.15rem !important;
            height: 2.15rem !important;
            max-height: 2.15rem !important;
            padding: 0 !important;
            border-radius: 0.55rem !important;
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

            /* Garde aussi les contrôles de préparation sur une seule ligne. */
            div[class*="st-key-prep_control_"] [data-testid="stHorizontalBlock"] {
                display: flex !important;
                flex-direction: row !important;
                flex-wrap: nowrap !important;
                align-items: center !important;
                gap: 0.35rem !important;
                width: 100% !important;
                overflow: visible !important;
            }
            div[class*="st-key-prep_control_"] [data-testid="stHorizontalBlock"] > div,
            div[class*="st-key-prep_control_"] [data-testid="column"] {
                min-width: 0 !important;
                width: auto !important;
                padding-left: 0 !important;
                padding-right: 0 !important;
            }
            div[class*="st-key-prep_control_"] [data-testid="stHorizontalBlock"] > div:nth-child(1) {
                flex: 1 1 auto !important;
            }
            div[class*="st-key-prep_control_"] [data-testid="stHorizontalBlock"] > div:nth-child(2),
            div[class*="st-key-prep_control_"] [data-testid="stHorizontalBlock"] > div:nth-child(4) {
                flex: 0 0 2.35rem !important;
                max-width: 2.35rem !important;
            }
            div[class*="st-key-prep_control_"] [data-testid="stHorizontalBlock"] > div:nth-child(3) {
                flex: 0 0 4.3rem !important;
                max-width: 4.3rem !important;
            }
            div[class*="st-key-prep_control_"] div.stButton > button {
                min-height: 2.25rem !important;
                height: 2.25rem !important;
                width: 2.25rem !important;
                padding: 0 !important;
                border-radius: 0.55rem !important;
            }
            div[class*="st-key-prep_control_"] .toggle-value,
            div[class*="st-key-prep_control_"] .stat-value {
                font-size: 1.05rem !important;
                padding-top: 0 !important;
                line-height: 2.25rem !important;
                min-height: 2.25rem !important;
                overflow: hidden !important;
                white-space: nowrap !important;
                text-overflow: ellipsis !important;
            }
            div[class*="st-key-prep_control_ship_stat_"] [data-testid="stHorizontalBlock"] > div:nth-child(3) {
                flex: 0 0 2.7rem !important;
                max-width: 2.7rem !important;
            }
            div[class*="st-key-prep_control_ship_stat_"] .stat-value {
                font-size: 1.25rem !important;
                font-weight: 900 !important;
            }
            div[class*="st-key-prep_control_ship_type_"] [data-testid="stHorizontalBlock"] > div:nth-child(1) {
                flex: 0 0 3.25rem !important;
                max-width: 3.25rem !important;
            }
            div[class*="st-key-prep_control_ship_type_"] [data-testid="stHorizontalBlock"] > div:nth-child(3) {
                flex: 1 1 auto !important;
                max-width: none !important;
            }
            div[class*="st-key-prep_control_ship_type_"] .toggle-value {
                line-height: 1.08rem !important;
                min-height: 2.25rem !important;
                padding-top: 0.08rem !important;
                white-space: normal !important;
                overflow: visible !important;
                text-overflow: clip !important;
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

VIES = {"T-70 X-wing": 7, "TIE/fo Fighter": 6, "TIE/in Interceptor": 7,
        "UT-60D U-wing": 10, "YT-2400 Light Freighter": 10}
EQUIPES = ["Neutre", "Rebelles", "Empire", "Crapule"]
TYPES = ["TIE/fo Fighter"] * 4 + ["TIE/in Interceptor"] * 2 + [
    "YT-2400 Light Freighter", "T-70 X-wing", "T-70 X-wing", "UT-60D U-wing", "Autre"]
COLONNE_ENVIRONNEMENT = "☄️ Environnement"

FACTEUR_PENALITE_DOMMAGES = 0.5


def numero_vaisseau(index):
    lettres = ""
    while index >= 0:
        index, reste = divmod(index, 26)
        lettres = chr(65 + reste) + lettres
        index -= 1
    return lettres


def equipe_par_defaut(type_v):
    return {
        "TIE/in Interceptor": "Empire", "YT-2400 Light Freighter": "Empire",
        "T-70 X-wing": "Rebelles", "UT-60D U-wing": "Rebelles",
    }.get(type_v, "Neutre")


def ligne_vaisseau(index):
    type_v = TYPES[index] if index < len(TYPES) else "Autre"
    return {"Numéro": numero_vaisseau(index), "Vaisseau": type_v, "Joueurs": "",
            "Équipe": equipe_par_defaut(type_v), "Tier": 0, "Vie": VIES.get(type_v, 1),
            "Valeur": 1.0, "Masqué": False}


def importer_flotte(table, joueurs):
    table = table.fillna("").rename(columns={"ID": "Numéro", "Propriétaire": "Joueurs"})
    equipes = dict(zip(joueurs.get("Joueur", []), joueurs.get("Équipe", [])))
    flotte = []
    for i, (_, ancienne) in enumerate(table.iterrows()):
        ligne = ligne_vaisseau(i)
        ligne.update({k: ancienne[k] for k in ligne if k in ancienne})
        nom = str(ligne["Joueurs"]).strip()
        ligne["Joueurs"] = nom
        equipe = ancienne.get("Équipe", equipes.get(nom))
        ligne["Équipe"] = equipe if equipe in EQUIPES else equipe_par_defaut(ligne["Vaisseau"])
        ligne["Tier"] = min(3, max(0, int(ligne["Tier"] or 0)))
        ligne["Vie"] = VIES.get(ligne["Vaisseau"], max(1, int(ligne["Vie"] or 1)))
        ligne["Valeur"] = float(ligne["Valeur"] or 0)
        ligne["Masqué"] = str(ligne["Masqué"]).lower() == "true"
        flotte.append(ligne)
    harmoniser_proprietaires(flotte, [])
    return pd.DataFrame(flotte)


def harmoniser_proprietaires(flotte, precedents):
    """Une identité et une équipe par propriétaire, même avec plusieurs vaisseaux."""
    anciens = {v["Numéro"]: v for v in precedents}
    noms = {nom_normalise(v["Joueurs"]): v["Joueurs"] for v in precedents if v["Joueurs"]}
    groupes = {}
    for v in flotte:
        cle = nom_normalise(v["Joueurs"])
        if cle:
            groupes.setdefault(cle, []).append(v)
    for cle, vaisseaux in groupes.items():
        nom = noms.get(cle, vaisseaux[0]["Joueurs"])
        existants = [v for v in vaisseaux if nom_normalise(anciens.get(v["Numéro"], {}).get("Joueurs", "")) == cle]
        modifications = [v for v in existants if v["Équipe"] != anciens[v["Numéro"]]["Équipe"]]
        equipes = {v["Équipe"] for v in modifications}
        if len(equipes) > 1:
            raise ValueError(f"Deux équipes différentes ont été choisies pour {nom}. Choisis une seule équipe.")
        equipe = (modifications or existants or vaisseaux)[0]["Équipe"]
        for v in vaisseaux:
            v["Joueurs"] = nom
            v["Équipe"] = equipe


def flotte_active():
    flotte = st.session_state.vaisseaux
    return flotte.loc[flotte["Joueurs"].str.strip().ne("")].copy()


def joueurs_actuels():
    return flotte_active()["Joueurs"].drop_duplicates().tolist()


def equipe_du_joueur(nom):
    flotte = flotte_active()
    equipes = flotte.loc[flotte["Joueurs"] == nom, "Équipe"]
    return equipes.iloc[0] if len(equipes) else None


def valeur_touche(v):
    return v["Valeur"] if v["Vaisseau"] == "Autre" else 1 + v["Tier"] / 10

def nom_normalise(nom) -> str:
    """Nettoie un nom pour comparer plus facilement, même si le nom est un chiffre."""
    return str(nom).strip().casefold()


def cle_streamlit(valeur) -> str:
    """Crée une clé simple pour les widgets et les conteneurs Streamlit."""
    return str(valeur).encode("utf-8").hex()


def trouver_colonne_joueur(df: pd.DataFrame, joueur):
    """Trouve la bonne colonne même si le joueur est entré comme nombre dans Sheets."""
    joueur_clean = nom_normalise(joueur)
    for colonne in df.columns:
        if nom_normalise(colonne) == joueur_clean:
            return colonne
    return None


def calculer_detail_pointage_joueur(joueur):
    """Crée un log détaillé du calcul du pointage pour un joueur."""
    joueur = str(joueur).strip()
    joueur_clean = nom_normalise(joueur)

    vaisseaux_df = flotte_active()
    touches_df = st.session_state.touches.copy()
    touches_df.index = touches_df.index.astype(str).str.strip()
    touches_df.columns = [str(col).strip() for col in touches_df.columns]

    colonne_joueur = trouver_colonne_joueur(touches_df, joueur)

    lignes_gagnees = []
    lignes_perdues = []
    total_gagne = 0.0
    total_perdu = 0.0

    for _, ship_row in vaisseaux_df.iterrows():
        ship_id = str(ship_row.get("Numéro", "")).strip()
        proprietaire = str(ship_row.get("Joueurs", "")).strip()
        type_vaisseau = str(ship_row.get("Vaisseau", "")).strip()

        if not ship_id or ship_id not in touches_df.index:
            continue

        valeur_marginale = valeur_touche(ship_row)

        # Points gagnés par ce joueur contre ce vaisseau.
        if colonne_joueur is not None:
            touches_causees = int(touches_df.loc[ship_id, colonne_joueur])
            if touches_causees != 0:
                points = touches_causees * valeur_marginale
                total_gagne += points
                lignes_gagnees.append(
                    f"{joueur} a touché {touches_causees} fois le vaisseau {ship_id} "
                    f"({type_vaisseau}) qui appartient à {proprietaire}: {points:.2f} PV gagnés."
                )

        # Une touche rapporte sa pleine valeur à l'attaquant, mais la cible
        # ne perd que la moitié de cette valeur dans son classement.
        if nom_normalise(proprietaire) == joueur_clean:
            for source in touches_df.columns:
                touches_recues = int(touches_df.loc[ship_id, source])
                if touches_recues == 0:
                    continue

                points = (
                    touches_recues
                    * valeur_marginale
                    * FACTEUR_PENALITE_DOMMAGES
                )
                total_perdu += points

                if nom_normalise(source) == nom_normalise(COLONNE_ENVIRONNEMENT):
                    source_txt = "l'environnement"
                else:
                    source_txt = str(source)

                lignes_perdues.append(
                    f"{joueur} a été touché {touches_recues} fois sur son vaisseau {ship_id} "
                    f"({type_vaisseau}) par {source_txt}: {points:.2f} PV perdus."
                )

    bonus_pv = int(st.session_state.bonus_points.get(joueur, 0))
    total_individuel = total_gagne - total_perdu + bonus_pv

    return {
        "gains": lignes_gagnees,
        "pertes": lignes_perdues,
        "bonus_pv": bonus_pv,
        "total_gagne": round(total_gagne, 2),
        "total_perdu": round(total_perdu, 2),
        "total_individuel": round(total_individuel, 2),
    }


def nombre(valeur):
    return f"{valeur:.2f}".replace(".", ",")


def construire_detail_pointage_html(joueur_nom, recompense):
    detail = calculer_detail_pointage_joueur(joueur_nom)
    blocs = ["<details class='calcul-joueur'><summary>Détails du calcul</summary>"]

    def carte(titre, total, lignes, formule):
        contenu = "".join(
            f"<div class='calcul-poste'><span>{html.escape(label)}</span>"
            f"<b>{html.escape(str(valeur))}</b></div>" for label, valeur in lignes
        )
        blocs.append(
            f"<section class='calcul-bloc'><div class='calcul-entete'><strong>{titre}</strong><b>{total}</b></div>"
            f"{contenu}<div class='calcul-formule'>{formule}</div></section>"
        )

    attaque = nombre(detail["total_gagne"])
    pertes = nombre(detail["total_perdu"])
    bonus = detail["bonus_pv"]
    score = nombre(detail["total_individuel"])
    carte("Points de victoire", f"{score} PV",
          [("Attaques infligées", f"{attaque} PV"), ("Pénalité pour dégâts reçus", f"{pertes} PV"),
           ("Points de victoire de mission", f"{bonus} PV")],
          f"Score individuel = {attaque} − {pertes} + ({bonus}) = {score} PV")
    blocs.append("<details class='calcul-touches'><summary>Voir les touches</summary>")
    for titre, cle, vide in [("Attaques infligées", "gains", "Aucune touche infligée."),
                             ("Dégâts reçus", "pertes", "Aucun dégât reçu.")]:
        blocs.append(f"<strong>{titre}</strong><ul>")
        blocs.extend(f"<li>{html.escape(phrase)}</li>" for phrase in detail[cle] or [vide])
        blocs.append("</ul>")
    blocs.append("</details>")

    if st.session_state.devoiler_recompenses:
        r = recompense
        carte("Crédits", f"{r['Crédits']} crédits",
              [(f"Rang individuel · {r['Rang']}", f"{r['Base crédits']} crédits"),
               (f"Prime d’équipe · rang {r['Rang équipe']}", f"{r['Prime équipe']} crédits"),
               ("Crédits de mission reçus", f"{r['Bonus crédits']} crédits")],
              f"Total des crédits = {r['Base crédits']} + {r['Prime équipe']} + ({r['Bonus crédits']}) = {r['Crédits']} crédits")
        carte("Expérience", f"{r['XP']} XP",
              [(f"XP d’attaque · {attaque} points arrondis", f"{r['Base XP']} XP"),
               ("XP de mission reçue", f"{r['Bonus XP']} XP")],
              f"Total de l’expérience = {r['Base XP']} + ({r['Bonus XP']}) = {r['XP']} XP")

    blocs.append("</details>")
    return "".join(blocs)


def rapport_partie_pdf(resultats, instant):
    from io import BytesIO
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer

    sortie = BytesIO()
    doc = SimpleDocTemplate(sortie, pagesize=letter, leftMargin=40, rightMargin=40,
                            topMargin=38, bottomMargin=45, title="Pointage Escadron — Rapport de partie")
    styles = getSampleStyleSheet()
    cellule = ParagraphStyle("Cellule", fontName="Helvetica", fontSize=9, leading=12)
    entete = ParagraphStyle("Entête", parent=cellule, fontName="Helvetica-Bold", textColor=colors.white)
    histoire = [Paragraph("Pointage Escadron", styles["Title"]),
                Paragraph(f"Rapport du maître de jeu · {instant:%Y-%m-%d à %H:%M %Z}", styles["Normal"])]

    def tableau(titre, colonnes, lignes, largeurs):
        histoire.append(Paragraph(titre, styles["Heading2"]))
        def ligne(valeurs, style):
            return [Paragraph(html.escape(str(v)), style) for v in valeurs]
        donnees = [ligne(colonnes, entete)] + [ligne(r, cellule) for r in lignes]
        if len(donnees) == 1:
            histoire.append(Paragraph("Aucune donnée enregistrée.", styles["Normal"]))
            return
        table = Table(donnees, colWidths=[doc.width * w for w in largeurs], repeatRows=1, hAlign="LEFT")
        table.setStyle(TableStyle([
            ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#233a52")),
            ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#edf2f6")]),
            ("VALIGN", (0,0), (-1,-1), "TOP"),
        ]))
        histoire.extend([table, Spacer(1, 6)])

    visibles = resultats.loc[~resultats["Masqué"]] if not resultats.empty else resultats
    equipes = []
    if not resultats.empty:
        for groupe, membres in resultats.groupby("Groupe"):
            equipes.append((int(membres.iloc[0]["Rang équipe"]), groupe,
                            nombre(membres.iloc[0]["Points de victoire d'équipe"])))
    tableau("Classement des équipes", ["Rang", "Équipe", "Points"], sorted(equipes), [.12,.68,.20])
    tableau("Classement individuel", ["Rang", "Joueur", "Attaque", "Pénalité", "PV mission", "Score"],
            [(r["Rang"], r["Joueur"], nombre(r["Points d'attaque"]), nombre(r["Dommages reçus"]),
              r["Bonus PV"], nombre(r["Points de victoire individuels"])) for _, r in visibles.iterrows()],
            [.09,.31,.15,.15,.16,.14])
    tableau("Crédits et expérience", ["Joueur", "Cr. rang", "Cr. équipe", "Cr. mission", "Total cr.", "XP attaque", "XP mission", "Total XP"],
            [(r["Joueur"], r["Base crédits"], r["Prime équipe"], r["Bonus crédits"], r["Crédits"],
              r["Base XP"], r["Bonus XP"], r["XP"]) for _, r in visibles.iterrows()],
            [.24,.10,.11,.12,.10,.11,.12,.10])
    touches, flotte = synchroniser_table_touches()
    escadron = []
    impacts = []
    for _, v in flotte.iterrows():
        ident = v["Numéro"]
        etat = calculer_etat_vaisseau(v, touches)
        escadron.append((f"{ident} · {v['Vaisseau']}", v["Joueurs"], v["Équipe"],
                         "—" if v["Vaisseau"] == "Autre" else v["Tier"], nombre(valeur_touche(v)),
                         f"{etat['vie_actuelle']}/{etat['vie_totale']}", etat["morts"], "Oui" if v["Masqué"] else "Non"))
        for source, n in touches.loc[ident].items():
            if n:
                impacts.append(("Environnement" if source == COLONNE_ENVIRONNEMENT else source,
                                f"{ident} · {v['Joueurs']}", n, nombre(n * valeur_touche(v))))
    tableau("Vaisseaux en jeu", ["Vaisseau", "Pilote", "Équipe", "Tier", "Pts / touche", "Vie", "Morts", "Masqué"],
            escadron, [.22,.19,.14,.06,.12,.09,.08,.10])
    tableau("Touches enregistrées", ["Source", "Cible", "Touches", "Valeur des dégâts"], impacts, [.3,.34,.14,.22])

    def pied_de_page(canvas, document):
        canvas.setFont("Helvetica", 9)
        canvas.drawRightString(letter[0]-40, 24, f"Pointage Escadron  |  {document.page}")

    doc.build(histoire, onFirstPage=pied_de_page, onLaterPages=pied_de_page)
    return sortie.getvalue()


def calculer_etat_vaisseau(ship_row, touches_df: pd.DataFrame) -> dict:
    """Calcule la vie restante d'un vaisseau selon les touches reçues."""
    ship_id = str(ship_row.get("Numéro", "")).strip()
    points_de_vie_total = ship_row["Vie"]
    if ship_id in touches_df.index:
        touches_recues = pd.to_numeric(touches_df.loc[ship_id], errors="coerce").fillna(0).sum()
    else:
        touches_recues = 0

    touches_recues_effectives = max(0, touches_recues)

    if points_de_vie_total > 0:
        morts = int(touches_recues_effectives // points_de_vie_total)
        vie_actuelle = points_de_vie_total - (touches_recues_effectives % points_de_vie_total)
        if touches_recues_effectives == 0:
            vie_actuelle = points_de_vie_total
    else:
        morts = 0
        vie_actuelle = 0

    return {
        "vie_actuelle": int(vie_actuelle),
        "vie_totale": int(points_de_vie_total),
        "morts": morts,
        "touches_recues": int(touches_recues),
    }


def construire_resume_vaisseaux_joueur_html(
    joueur,
    vaisseaux_df: pd.DataFrame,
    touches_df: pd.DataFrame,
    titre="Vaisseaux contrôlés",
):
    """Retourne un petit résumé HTML des vaisseaux contrôlés par un joueur."""
    joueur_clean = nom_normalise(joueur)
    lignes = []

    for _, ship_row in vaisseaux_df.iterrows():
        proprietaire = str(ship_row.get("Joueurs", "")).strip()
        if nom_normalise(proprietaire) != joueur_clean:
            continue

        ship_id = html.escape(str(ship_row.get("Numéro", "")).strip())
        type_vaisseau = html.escape(str(ship_row.get("Vaisseau", "")).strip())
        etat = calculer_etat_vaisseau(ship_row, touches_df)
        morts_txt = f" · {etat['morts']} mort" + ("s" if etat["morts"] > 1 else "") if etat["morts"] > 0 else ""

        lignes.append(
            "".join([
                '<div class="health-line">',
                f'<span><span class="health-ship">{ship_id}</span> · {type_vaisseau}</span>',
                f'<span class="health-value">Vie {etat["vie_actuelle"]}/{etat["vie_totale"]}{morts_txt}</span>',
                '</div>',
            ])
        )

    titre_html = html.escape(str(titre))

    if not lignes:
        return "".join([
            '<div class="health-summary">',
            f'<div class="health-summary-title">{titre_html}</div>',
            'Aucun vaisseau assigné.',
            '</div>',
        ])

    return "".join([
        '<div class="health-summary">',
        f'<div class="health-summary-title">{titre_html}</div>',
        *lignes,
        '</div>',
    ])


def afficher_resume_vaisseaux_joueur(joueur, vaisseaux_df: pd.DataFrame, touches_df: pd.DataFrame):
    """Affiche un petit résumé des vaisseaux contrôlés par un joueur dans la page Pointage."""
    st.markdown(
        construire_resume_vaisseaux_joueur_html(joueur, vaisseaux_df, touches_df),
        unsafe_allow_html=True,
    )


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
    cols[0].markdown(html.escape(str(etiquette)))

    if cols[1].button("−", key=f"bonus_minus_{cle}", use_container_width=True):
        ajuster_bonus(joueur, categorie, -1)

    cols[2].markdown(f"<div class='hit-value'>{int(valeur)}</div>", unsafe_allow_html=True)

    if cols[3].button("+", key=f"bonus_plus_{cle}", use_container_width=True):
        ajuster_bonus(joueur, categorie, 1)



def afficher_statistique(titre, resultats, unite):
    lignes = []
    for nom, valeur in resultats:
        lignes.append(f"<div class='stat-ligne'><span>{html.escape(nom)}</span>"
                      f"<strong>{valeur:g} {unite}</strong></div>")
    if not lignes:
        lignes.append("<div class='stat-ligne'>Aucune attaque enregistrée</div>")
    st.markdown(f"<section class='stat-carte'><h3>{titre}</h3>{''.join(lignes)}</section>",
                unsafe_allow_html=True)


def classement():
    touches, flotte = synchroniser_table_touches()
    lignes = []
    for nom, vaisseaux in flotte.groupby("Joueurs", sort=False):
        detail = calculer_detail_pointage_joueur(nom)
        equipe = vaisseaux.iloc[0]["Équipe"]
        escadron = []
        degats = 0
        for _, v in vaisseaux.iterrows():
            etat = calculer_etat_vaisseau(v, touches)
            degats += etat["touches_recues"] * valeur_touche(v)
            if not v["Masqué"]:
                escadron.append((f"{v['Numéro']} · {v['Vaisseau']}", f"{etat['vie_actuelle']}/{etat['vie_totale']}"))
        lignes.append({
            "Joueur": nom, "Équipe": equipe,
            "Groupe": f"Neutre · {nom}" if equipe == "Neutre" else equipe,
            "Escadron": escadron,
            "Points d'attaque": detail["total_gagne"], "Dommages reçus": detail["total_perdu"],
            "Dégâts": round(degats, 2),
            "Cibles": int(touches[nom].gt(0).sum()), "Bonus PV": detail["bonus_pv"],
            "Points de victoire individuels": detail["total_individuel"], "Masqué": not escadron,
        })
    df = pd.DataFrame(lignes)
    if df.empty:
        return df
    total = "Points de victoire d'équipe"
    score = "Points de victoire individuels"
    totaux = df.groupby("Groupe")[score].sum().round(2)
    df[total] = df["Groupe"].map(totaux)
    groupes_visibles = df.loc[~df["Masqué"] | df["Équipe"].ne("Neutre"), "Groupe"].unique()
    rang_equipe = totaux.loc[groupes_visibles].rank(ascending=False, method="min")
    df = df.loc[df["Groupe"].isin(groupes_visibles)].copy()
    df["Rang"] = df[score].where(~df["Masqué"]).rank(ascending=False, method="min").fillna(0).astype(int)
    df["Rang équipe"] = df["Groupe"].map(rang_equipe).astype(int)
    df["Base crédits"] = df["Rang"].map({0: 0, 1: 7, 2: 6, 3: 5}).fillna(4).astype(int)
    df["Prime équipe"] = df["Rang équipe"].map({1: 3, 2: 1}).fillna(0).astype(int)
    df["Bonus crédits"] = df["Joueur"].map(st.session_state.bonus_credits).fillna(0).astype(int)
    df["Crédits"] = df["Base crédits"] + df["Prime équipe"] + df["Bonus crédits"]
    df["Base XP"] = df["Points d'attaque"].round().astype(int)
    df["Bonus XP"] = df["Joueur"].map(st.session_state.bonus_xp).fillna(0).astype(int)
    df["XP"] = df["Base XP"] + df["Bonus XP"]
    return df.sort_values([score, "Joueur"], ascending=[False, True])


if "vaisseaux" not in st.session_state:
    st.session_state.vaisseaux = pd.DataFrame([ligne_vaisseau(i) for i in range(11)])
if "touches" not in st.session_state:
    st.session_state.touches = pd.DataFrame()
st.session_state.setdefault("revision", 0)
st.session_state.setdefault("supplements", 0)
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

if "confirm_sauvegarde_manuelle" not in st.session_state:
    st.session_state.confirm_sauvegarde_manuelle = False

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
        "Campagne",
    ]
else:
    pages_disponibles = ["Tableau de classement", "Campagne"]

page = st.sidebar.radio("Menu", pages_disponibles)

st.sidebar.divider()
st.sidebar.caption(f"Dernière lecture Google : {st.session_state.derniere_lecture_google}")
st.sidebar.caption(f"Dernière sauvegarde Google : {st.session_state.derniere_sauvegarde_google}")

def afficher_erreur_google(erreur):
    if isinstance(erreur, gspread.exceptions.APIError) and erreur.response.status_code == 429:
        st.sidebar.warning("Limite Google Sheets atteinte. Attends une minute avant de réessayer.")
    else:
        st.sidebar.warning(str(erreur))


sheet = None

if mode == "Joueur":
    st.sidebar.info("Mode lecture seulement : le classement se rafraîchit automatiquement chaque minute.")

    if st_autorefresh is not None:
        st_autorefresh(interval=60000, key="refresh_joueur")
    else:
        st.sidebar.warning("Auto-refresh non actif. Ajoute streamlit-autorefresh dans requirements.txt.")

    st.sidebar.button("Rafraîchir maintenant", help="Affiche la dernière lecture partagée.")
    if page != "Campagne":
        try:
            sheet = connecter_google_sheet()
            charger_donnees_google_sheets(sheet)
        except Exception as e:
            afficher_erreur_google(e)
            if st.session_state.derniere_lecture_google == "Jamais":
                st.stop()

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

        if page != "Campagne" and not st.session_state.get("gm_charge"):
            charger_donnees_google_sheets(sheet)
            st.session_state.gm_charge = True

        if st.sidebar.button("Charger depuis Google Sheets"):
            charger_donnees_google_sheets(sheet)
            st.sidebar.success("Données chargées.")
            st.rerun()

        if not st.session_state.get("gm_charge"):
            pass
        elif not st.session_state.confirm_sauvegarde_manuelle:
            if st.sidebar.button("Sauvegarder vers Google Sheets"):
                st.session_state.confirm_sauvegarde_manuelle = True
                st.rerun()
        else:
            st.sidebar.warning(
                "Confirmer la sauvegarde? Cela va remplacer les données dans Google Sheets avec l'état actuel de l'app."
            )
            col_confirmer, col_annuler = st.sidebar.columns(2)

            if col_confirmer.button("Oui", key="confirmer_sauvegarde_google"):
                sauvegarder_donnees_google_sheets(sheet)
                st.session_state.confirm_sauvegarde_manuelle = False
                st.sidebar.success("Données sauvegardées.")

            if col_annuler.button("Annuler", key="annuler_sauvegarde_google"):
                st.session_state.confirm_sauvegarde_manuelle = False
                st.rerun()

    except Exception as e:
        afficher_erreur_google(e)
        if page != "Campagne" and not st.session_state.get("gm_charge"):
            st.stop()


# -----------------------------------
# Page 1: Préparation de jeu
# -----------------------------------

def confirmer_nouvelle_partie():
    st.write("Les noms, les équipes, les touches et les bonus seront effacés. "
             "Les vaisseaux A à K retrouveront leurs réglages de départ. "
             "Les ennemis ajoutés après K seront retirés.")
    annuler, confirmer = st.columns(2)
    if annuler.button("Annuler", key="annuler_reset"):
        st.session_state.confirm_reset = False
        st.rerun()
    if confirmer.button("Réinitialiser la partie", type="primary", key="confirmer_reset"):
        st.session_state.vaisseaux = pd.DataFrame([ligne_vaisseau(i) for i in range(len(TYPES))])
        st.session_state.touches = pd.DataFrame()
        st.session_state.bonus_points = {}
        st.session_state.bonus_credits = {}
        st.session_state.bonus_xp = {}
        st.session_state.devoiler_recompenses = False
        st.session_state.supplements = 0
        st.session_state.revision += 1
        st.session_state.confirm_reset = False
        synchroniser_table_touches()
        st.session_state.reset_sauvegarde = sauvegarder_auto()
        st.rerun()


def pages_bd():
    dossier = Path(__file__).resolve().parent / "images"
    extensions = {".png", ".jpg", ".jpeg", ".webp"}
    try:
        images = [p for p in dossier.iterdir()
                  if p.is_file() and p.suffix.lower() in extensions and re.match(r"^[0-9]", p.stem)]
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return []
    def ordre(p):
        return ([int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", p.name)], p.name)
    return sorted(images, key=ordre)


@st.cache_data(ttl=30, show_spinner=False)
def lire_progression_bd(id_feuille, _feuille):
    try:
        onglet = _feuille.worksheet("campagne")
        return onglet.acell("A1").value or "[]"
    except gspread.WorksheetNotFound:
        return "[]"
    except gspread.exceptions.APIError as erreur:
        if erreur.response.status_code == 429:
            return None
        raise


def afficher_campagne(maitre):
    st.header("Campagne")
    guide = Path(__file__).resolve().with_name("Guide-joueurs-X-Wing.pdf")
    if guide.is_file():
        st.download_button("Télécharger le guide des joueurs", guide.read_bytes(),
                           file_name=guide.name, mime="application/pdf")
    else:
        st.caption("Le guide des joueurs sera disponible ici.")
    pages = pages_bd()
    if not pages:
        st.info("Aucune page de BD disponible.")
        if maitre:
            st.caption("Place les planches dans le dossier images à côté de app.py. "
                       "Commence chaque nom de planche par son numéro.")
        return
    try:
        feuille = connecter_google_sheet()
        valeur = lire_progression_bd(feuille.id, feuille)
        if valeur is None:
            st.warning("Limite de lecture Google Sheets atteinte. Réessaie dans une minute.")
            return
        publiees = json.loads(valeur)
        if not isinstance(publiees, list) or not all(isinstance(n, str) for n in publiees):
            raise ValueError("Progression de campagne invalide")
    except Exception:
        st.warning("La progression de la campagne est indisponible. Réessaie dans un instant.")
        return
    autorisees = set(publiees)
    accessibles = [p for p in pages if p.name in autorisees]
    nb = len(accessibles)
    st.progress(nb / len(pages), text=f"Progression du groupe · {nb} / {len(pages)} pages dévoilées")
    if maitre:
        with st.expander("Contrôler les pages dévoilées", expanded=True):
            with st.form("publication_bd"):
                limite = st.number_input("Dévoiler jusqu’à la page", min_value=0, max_value=len(pages),
                                         value=nb, step=1, key=f"limite_bd_{nb}")
                publier = st.form_submit_button("Appliquer aux joueurs")
            if publier:
                try:
                    noms = [p.name for p in pages[:limite]]
                    onglet = get_worksheet(feuille, "campagne")
                    onglet.update(range_name="A1", values=[[json.dumps(noms, ensure_ascii=False)]])
                    lire_progression_bd.clear(feuille.id, feuille)
                except Exception:
                    st.error("La modification n’a pas pu être enregistrée.")
                else:
                    st.rerun()
    consultation = pages if maitre else accessibles
    if not consultation:
        st.info("La première page sera disponible lorsque le maître de jeu la dévoilera.")
        return
    indices = {p: i for i, p in enumerate(pages, 1)}
    def etiquette(p):
        statut = ""
        if maitre:
            statut = " · dévoilée" if p.name in autorisees else " · masquée"
        return f"Page {indices[p]}{statut}"
    courante = st.selectbox("Page à lire", consultation, format_func=etiquette,
                            index=0 if maitre else len(consultation)-1,
                            key="lecture_bd_gm" if maitre else "lecture_bd_joueur")
    st.image(str(courante), use_container_width=True)


if page == "Campagne":
    afficher_campagne(mode == "Maître de jeu" and st.session_state.gm_authentifie)
elif page == "Préparation de jeu":
    st.header("Préparation de jeu")
    if "reset_sauvegarde" in st.session_state:
        if st.session_state.pop("reset_sauvegarde"):
            st.success("Nouvelle partie prête. La réinitialisation a été enregistrée.")
        else:
            st.warning("La partie a été réinitialisée dans l’application. La sauvegarde Google Sheets a échoué. "
                       "Utilise « Sauvegarder vers Google Sheets » pour réessayer.")
    if "preparation_harmonisee" in st.session_state:
        if st.session_state.pop("preparation_harmonisee"):
            st.success("Préparation enregistrée. Les vaisseaux de chaque joueur partagent la même équipe.")
        else:
            st.warning("Préparation mise à jour dans l’application. La sauvegarde Google Sheets a échoué.")
    st.caption("Une ligne par vaisseau. Répète le nom pour attribuer plusieurs vaisseaux au même joueur. Laisse le nom vide pour le retirer de la partie.")
    flotte = st.session_state.vaisseaux.to_dict("records")
    for _ in range(st.session_state.supplements):
        flotte.append(ligne_vaisseau(len(flotte)))
    with st.form("preparation"):
        for v in flotte:
            ident = v["Numéro"]
            prefix = f"prep_{st.session_state.revision}_{ident}_"
            autre = v["Vaisseau"] == "Autre"
            with st.container(border=True):
                cols = st.columns([1.5, 1.5, 1.2, 1, 1] if autre else [1.5, 1.5, 1.2, 1])
                if ident in ("E", "F"):
                    choix = TYPES[3:5]
                    v["Vaisseau"] = cols[0].selectbox(f"Vaisseau {ident}", choix, index=choix.index(v["Vaisseau"]), key=prefix+"type")
                else:
                    cols[0].write(f"**{ident} · {v['Vaisseau']}**")
                v["Joueurs"] = cols[1].text_input("Nom", v["Joueurs"], key=prefix+"nom").strip()
                v["Équipe"] = cols[2].selectbox("Équipe", EQUIPES, index=EQUIPES.index(v["Équipe"]), key=prefix+"equipe")
                if autre:
                    v["Vie"] = cols[3].number_input("Vies", 1, value=int(v["Vie"]), key=prefix+"vie")
                    v["Valeur"] = cols[4].number_input("Points par touche", 0.0, value=float(v["Valeur"]), step=0.1, key=prefix+"valeur")
                    v["Masqué"] = st.checkbox("Masquer cet ennemi dans les classements", v["Masqué"], key=prefix+"masque")
                else:
                    v["Vie"] = VIES[v["Vaisseau"]]
                    v["Tier"] = cols[3].selectbox("Tier", range(4), index=int(v["Tier"]), key=prefix+"tier")
        enregistrer = st.form_submit_button("Enregistrer la préparation", type="primary")
        ajouter = st.form_submit_button("＋ Ajouter un ennemi")
    if ajouter:
        st.session_state.supplements += 1
        st.rerun()
    if enregistrer:
        noms = [v["Joueurs"].casefold() for v in flotte if v["Joueurs"]]
        reserves = {COLONNE_ENVIRONNEMENT.casefold(), "vaisseau"}
        if reserves.intersection(noms):
            st.error("Les noms Vaisseau et Environnement sont réservés.")
        else:
            saisie = pd.DataFrame(flotte)
            anciens = st.session_state.vaisseaux.set_index("Numéro")
            for v in flotte:
                if v["Numéro"] in ("E", "F") and v["Numéro"] in anciens.index:
                    ancien = anciens.loc[v["Numéro"]]
                    if (v["Vaisseau"] != ancien["Vaisseau"]
                            and v["Équipe"] == ancien["Équipe"] == equipe_par_defaut(ancien["Vaisseau"])):
                        v["Équipe"] = equipe_par_defaut(v["Vaisseau"])
            try:
                harmoniser_proprietaires(flotte, st.session_state.vaisseaux.to_dict("records"))
            except ValueError as erreur:
                st.error(str(erreur))
                st.stop()
            st.session_state.vaisseaux = pd.DataFrame(flotte)
            st.session_state.supplements = 0
            synchroniser_table_touches()
            sauve = sauvegarder_auto("Préparation enregistrée.")
            if not saisie.equals(st.session_state.vaisseaux):
                st.session_state.revision += 1
                st.session_state.preparation_harmonisee = sauve
                st.rerun()
    if st.button("Réinitialiser les données de la partie", key="ouvrir_reset"):
        st.session_state.confirm_reset = True
    if st.session_state.get("confirm_reset"):
        confirmer_nouvelle_partie()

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
                        f"<div class='ship-label'>{html.escape(attaquant)}</div>"
                        f"<div class='ship-owner'>Équipe : {equipe_attaquant}</div>",
                        unsafe_allow_html=True,
                    )
                    afficher_resume_vaisseaux_joueur(attaquant, vaisseaux_assignes, touches_actuelles)

                st.markdown("**Touches infligées**")

                cible_affichee = False

                for _, ship_row in vaisseaux_assignes.iterrows():
                    ship_id = str(ship_row["Numéro"]).strip()
                    proprietaire = str(ship_row["Joueurs"]).strip()
                    type_vaisseau = str(ship_row.get("Vaisseau", "")).strip()
                    equipe_proprietaire = equipe_du_joueur(proprietaire)

                    meme_proprietaire = nom_normalise(attaquant) == nom_normalise(proprietaire)
                    meme_equipe = equipe_proprietaire != "Neutre" and equipe_du_joueur(attaquant) == equipe_proprietaire

                    if est_environnement:
                        meme_proprietaire = False
                        meme_equipe = False

                    if meme_proprietaire or meme_equipe:
                        continue

                    cible_affichee = True
                    valeur_actuelle = int(touches_actuelles.loc[ship_id, attaquant])
                    etat_cible = calculer_etat_vaisseau(ship_row, touches_actuelles)
                    morts_cible = etat_cible["morts"]
                    texte_morts = (
                        f" · {morts_cible} mort" + ("s" if morts_cible > 1 else "")
                        if morts_cible > 0
                        else ""
                    )

                    cle_touche = cle_streamlit(f"{attaquant}_{ship_id}")
                    cols = st.columns([3.4, 0.55, 0.65, 0.55])
                    cols[0].markdown(
                        "<div class='target-ship-info'>"
                        f"<div class='target-ship-heading'><strong>{html.escape(ship_id)}</strong> "
                        f"— {html.escape(proprietaire)}</div>"
                        f"<div class='target-ship-meta'>{html.escape(type_vaisseau)}</div>"
                        f"<div class='target-ship-meta'>Vie "
                        f"{etat_cible['vie_actuelle']}/{etat_cible['vie_totale']}"
                        f"{html.escape(texte_morts)}</div>"
                        "</div>",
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
    resultats_df = classement()
    if mode == "Maître de jeu" and st.session_state.gm_authentifie and not flotte_active().empty:
        try:
            instant = datetime.now().astimezone()
            st.download_button("Exporter la partie en PDF", rapport_partie_pdf(resultats_df, instant),
                               file_name=f"Escadron_{instant:%Y-%m-%d_%Hh%M}.pdf", mime="application/pdf",
                               help="Rapport du maître de jeu avec les récompenses et les ennemis masqués.")
        except ModuleNotFoundError as erreur:
            if erreur.name != "reportlab":
                raise
            st.warning("Pour activer l’export PDF, installe reportlab dans l’environnement de l’application.")

    if resultats_df.empty:
        st.info("Aucun participant à afficher.")
        st.stop()
    resultats_equipes = resultats_df
    resultats_df = resultats_df.loc[~resultats_df["Masqué"]]
    equipes, individuel = st.tabs(["Équipes", "Individuel"])
    with equipes:
        gauche, droite = st.columns([2, 1])
        with gauche:
            total = "Points de victoire d'équipe"
            groupes = resultats_equipes.sort_values(total, ascending=False, kind="stable").groupby("Groupe", sort=False)
            lignes = ["<table class='overview'><thead><tr><th>Joueur</th><th>Vaisseau</th><th>Points</th><th>Vie</th></tr></thead><tbody>"]
            for groupe, membres in groupes:
                score = membres.iloc[0][total]
                lignes.append(f"<tr class='faction'><th colspan='2'>{html.escape(groupe)}</th><th colspan='2'>{score:.2f} pts</th></tr>")
                for _, membre in membres.loc[~membres["Masqué"]].iterrows():
                    for i, (vaisseau, vie) in enumerate(membre["Escadron"]):
                        cellules = [membre["Joueur"] if i == 0 else "", vaisseau,
                                    f"{membre['Points de victoire individuels']:.2f}" if i == 0 else "", vie]
                        lignes.append("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in cellules) + "</tr>")
            lignes.append("</tbody></table>")
            st.markdown("<style>table.overview{width:100%;font-size:clamp(.78rem,1.6vw,1rem)}"
                        "table.overview td,table.overview th{padding:.22rem .42rem;overflow-wrap:anywhere}"
                        ".overview .faction{background:#273b54;color:white}</style>" + "".join(lignes), unsafe_allow_html=True)
        with droite:
            st.markdown("""<style>
                .stat-carte{border:1px solid #52677d;border-radius:.5rem;overflow:hidden;margin-bottom:.45rem}
                .stat-carte h3{background:#273b54;color:white;font-size:.96rem;padding:.4rem .65rem;margin:0}
                .stat-ligne{display:flex;justify-content:space-between;align-items:baseline;gap:.6rem;padding:.28rem .65rem}
                .stat-ligne span{overflow-wrap:anywhere}
                .stat-ligne strong{white-space:nowrap;font-variant-numeric:tabular-nums}
            </style>""", unsafe_allow_html=True)
            attaques = resultats_df.loc[resultats_df["Points d'attaque"] > 0]
            meilleurs = attaques.nlargest(3, "Points d'attaque", keep="all")
            afficher_statistique("Meilleurs attaquants", zip(meilleurs["Joueur"], meilleurs["Points d'attaque"]), "pts")
            for colonne, titre, seuil, unite in [("Dégâts", "Plus de dégâts reçus", 0.000001, "pts"),
                                                ("Cibles", "Plus de vaisseaux différents touchés", 2, "vaisseaux")]:
                maximum = resultats_df[colonne].max()
                if maximum >= seuil:
                    leaders = resultats_df.loc[resultats_df[colonne] == maximum]
                    afficher_statistique(titre, zip(leaders["Joueur"], leaders[colonne]), unite)
    with individuel:
        st.subheader("Classement individuel")
        if resultats_df.empty:
            st.info("Aucun participant visible.")
            st.stop()

        affichage_df = resultats_df[
            [
                "Joueur",
                "Équipe",
                "Points d'attaque",
                "Dommages reçus",
                "Bonus PV",
                "Points de victoire individuels",
                "Points de victoire d'équipe",
                "Rang",
                "Crédits",
                "XP",
            ]
        ].copy()

        if not st.session_state.devoiler_recompenses:
            affichage_df["Crédits"] = "?"
            affichage_df["XP"] = "?"

        vaisseaux_resume_df = flotte_active().loc[lambda f: ~f["Masqué"]]
        touches_resume_df = st.session_state.touches.copy()
        touches_resume_df.index = touches_resume_df.index.astype(str).str.strip()
        touches_resume_df.columns = [str(col).strip() for col in touches_resume_df.columns]

        # Mobile-friendly cards with a clear rank badge
        for index, row in affichage_df.iterrows():
            credits = row["Crédits"]
            xp = row["XP"]
            rang = int(row["Rang"])
            est_leader = rang == 1
            classe_carte = "rank-card leader" if est_leader else "rank-card"
            classe_badge = "rank-badge leader" if est_leader else "rank-badge"
            etiquette_leader = "<div class='leader-banner'>🏆 EN TÊTE</div>" if est_leader else ""

            joueur_nom = str(row["Joueur"])
            nom_joueur_html = html.escape(joueur_nom)
            credits_html = html.escape(str(credits))
            xp_html = html.escape(str(xp))
            equipe_html = html.escape(str(row["Équipe"]))
            points_equipe = float(row["Points de victoire d'équipe"])
            points_individuels = float(row["Points de victoire individuels"])
            points_attaque = float(row["Points d'attaque"])
            dommages_recus = float(row["Dommages reçus"])
            bonus_pv = int(row["Bonus PV"])

            resume_vaisseaux_html = construire_resume_vaisseaux_joueur_html(
                joueur_nom,
                vaisseaux_resume_df,
                touches_resume_df,
                titre="Vie des vaisseaux",
            )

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
                f'<div class="score-big">{points_individuels:.2f} pts individuels</div>',
                '<div class="small-muted">',
                f'Points d’équipe : {points_equipe:.2f}<br>',
                f'Attaques infligées : {points_attaque:.2f}<br>',
                f'Dommages reçus : {dommages_recus:.2f}<br>',
                f'Bonus PV : {bonus_pv}<br>',
                f'Crédits : {credits_html} &nbsp; | &nbsp; XP : {xp_html}',
                '</div>',
                resume_vaisseaux_html,
                construire_detail_pointage_html(joueur_nom, resultats_df.loc[index]),
                '</div>',
            ])

            st.markdown(carte_html, unsafe_allow_html=True)

        with st.expander("Voir le tableau détaillé"):
            styled_classement = (
                affichage_df.style.format(
                    {
                        "Points d'attaque": "{:.2f}",
                        "Dommages reçus": "{:.2f}",
                        "Points de victoire individuels": "{:.2f}",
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
                height=min(360, 38 + (len(affichage_df) + 1) * 36),
                column_config={
                    "Joueur": st.column_config.TextColumn("Joueur", width="small"),
                    "Équipe": st.column_config.TextColumn("Équipe", width="small"),
                    "Points d'attaque": st.column_config.NumberColumn("Attaques", width="small"),
                    "Dommages reçus": st.column_config.NumberColumn("Dommages", width="small"),
                    "Bonus PV": st.column_config.NumberColumn("Bonus PV", width="small"),
                    "Points de victoire individuels": st.column_config.NumberColumn("Pts indiv.", width="small"),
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

