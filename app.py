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
        st.session_state.vaisseaux_brouillon = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())
        st.session_state.vaisseaux_brouillon_modifie = False
        st.session_state.vaisseaux_brouillon_revision = (
            st.session_state.get("vaisseaux_brouillon_revision", 0) + 1
        )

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
        .calc-log {
            border: 1px solid rgba(255,255,255,0.18);
            border-radius: 14px;
            padding: 10px 12px;
            margin: 8px 0 14px 0;
            background: rgba(0,0,0,0.18);
            font-size: 0.78rem;
            line-height: 1.35rem;
            color: rgba(242,245,255,0.86);
        }
        .calc-log-title {
            font-size: 0.84rem;
            font-weight: 900;
            color: rgba(242,245,255,0.96);
            margin-bottom: 6px;
        }
        .calc-log-section {
            font-size: 0.76rem;
            font-weight: 900;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: rgba(242,245,255,0.72);
            margin-top: 8px;
            margin-bottom: 3px;
        }
        .calc-log-line {
            margin-bottom: 4px;
        }
        .calc-log-total {
            margin-top: 8px;
            padding-top: 6px;
            border-top: 1px solid rgba(255,255,255,0.14);
            font-weight: 900;
            color: rgba(242,245,255,0.96);
        }
        div[class*="st-key-details_calc_"] button {
            min-height: 1.75rem !important;
            height: 1.75rem !important;
            max-height: 1.75rem !important;
            padding: 0 0.55rem !important;
            border-radius: 0.45rem !important;
            font-size: 0.74rem !important;
            font-weight: 750 !important;
            opacity: 0.78;
            border-color: rgba(255,255,255,0.14) !important;
            background: rgba(255,255,255,0.05) !important;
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

VAISSEAUX_TYPE_VERROUILLE = set("ABCDGHIJ")
TYPES_TIE_EF = ["TIE/in Interceptor", "TIE/fo Fighter"]
FACTEUR_PENALITE_DOMMAGES = 0.5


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


def mettre_a_jour_liste_joueurs(joueurs_temp: pd.DataFrame) -> pd.DataFrame:
    """Met à jour les joueurs en gardant les équipes déjà choisies."""
    anciens = remplir_equipes_manquantes(st.session_state.joueurs.copy())
    equipe_par_nom = {
        nom_normalise(row["Joueur"]): int(row["Équipe"])
        for _, row in anciens.iterrows()
        if str(row.get("Joueur", "")).strip()
    }

    if "Joueur" not in joueurs_temp.columns:
        joueurs_temp["Joueur"] = ""

    noms = (
        joueurs_temp["Joueur"]
        .dropna()
        .astype(str)
        .str.strip()
        .loc[lambda s: s != ""]
        .tolist()
    )

    # Garde l'ordre d'entrée et évite les doublons.
    noms_uniques = []
    deja_vus = set()
    for nom in noms:
        cle = nom_normalise(nom)
        if cle in deja_vus:
            continue
        deja_vus.add(cle)
        noms_uniques.append(nom)

    lignes = []
    prochaine_equipe = 1

    for nom in noms_uniques:
        cle = nom_normalise(nom)
        equipe = equipe_par_nom.get(cle)

        if equipe is None:
            equipe = prochaine_equipe

        equipe = max(1, min(11, int(equipe)))
        lignes.append({"Joueur": nom, "Équipe": equipe})

        prochaine_equipe = min(11, equipe + 1)

    if not lignes:
        return pd.DataFrame({"Joueur": [], "Équipe": []})

    return remplir_equipes_manquantes(pd.DataFrame(lignes))


def ajuster_equipe_joueur(joueur, delta):
    """Change l'équipe d'un joueur avec des flèches."""
    joueur_clean = nom_normalise(joueur)
    joueurs_df = remplir_equipes_manquantes(st.session_state.joueurs.copy())

    for idx, row in joueurs_df.iterrows():
        if nom_normalise(row["Joueur"]) == joueur_clean:
            equipe = int(row["Équipe"])
            equipe = ((equipe - 1 + delta) % 11) + 1
            joueurs_df.at[idx, "Équipe"] = equipe
            break

    st.session_state.joueurs = remplir_equipes_manquantes(joueurs_df)
    synchroniser_table_touches()
    sauvegarder_auto("Équipe du joueur sauvegardée dans Google Sheets.")
    st.rerun()


def cycler_valeur(valeur_actuelle, options, delta):
    """Retourne la valeur suivante/précédente dans une liste circulaire."""
    options = [str(option) for option in options]
    if not options:
        return ""

    valeur_actuelle = str(valeur_actuelle).strip()

    try:
        idx = options.index(valeur_actuelle)
    except ValueError:
        idx = 0

    return options[(idx + delta) % len(options)]


def obtenir_vaisseaux_brouillon() -> pd.DataFrame:
    """Retourne la version brouillon des vaisseaux pour la préparation de jeu."""
    if "vaisseaux_brouillon" not in st.session_state:
        st.session_state.vaisseaux_brouillon = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())
        st.session_state.vaisseaux_brouillon_modifie = False

    return nettoyer_vaisseaux(st.session_state.vaisseaux_brouillon.copy())


def synchroniser_cles_chargement_vaisseaux():
    """Ancienne fonction conservée pour compatibilité.

    On ne modifie plus directement les clés des widgets de chargement,
    parce que Streamlit bloque la modification d'une clé après la création
    du widget. Les champs de chargement utilisent maintenant une clé qui
    dépend de la valeur du brouillon, donc ils se mettent à jour au prochain
    rafraîchissement sans causer d'erreur.
    """
    return


def mettre_a_jour_vaisseaux_brouillon(df: pd.DataFrame):
    """Met à jour le brouillon sans sauvegarder dans Google Sheets."""
    st.session_state.vaisseaux_brouillon = nettoyer_vaisseaux(df)
    st.session_state.vaisseaux_brouillon_modifie = True


def reinitialiser_vaisseaux_brouillon():
    """Annule les changements non sauvegardés des cartes de vaisseaux."""
    st.session_state.vaisseaux_brouillon = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())
    st.session_state.vaisseaux_brouillon_modifie = False
    st.session_state.vaisseaux_brouillon_revision = (
        st.session_state.get("vaisseaux_brouillon_revision", 0) + 1
    )
    st.rerun()


def enregistrer_vaisseaux_brouillon():
    """Applique le brouillon dans l'app, synchronise les calculs, puis sauvegarde."""
    st.session_state.vaisseaux = nettoyer_vaisseaux(st.session_state.vaisseaux_brouillon.copy())
    st.session_state.vaisseaux_brouillon = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())
    st.session_state.vaisseaux_brouillon_modifie = False
    st.session_state.vaisseaux_brouillon_revision = (
        st.session_state.get("vaisseaux_brouillon_revision", 0) + 1
    )
    synchroniser_table_touches()
    sauvegarder_auto("Vaisseaux appliqués et sauvegardés dans Google Sheets.")
    st.rerun()


def assigner_joueur_vaisseau(index_vaisseau, joueur):
    """Change le joueur assigné dans le brouillon, sans sauvegarde immédiate."""
    vaisseaux_df = obtenir_vaisseaux_brouillon()
    vaisseaux_df.at[index_vaisseau, "Joueurs"] = str(joueur).strip()
    mettre_a_jour_vaisseaux_brouillon(vaisseaux_df)


def ajuster_type_vaisseau(index_vaisseau, delta):
    """Change le type de vaisseau avec des flèches, sans sauvegarde immédiate."""
    vaisseaux_df = obtenir_vaisseaux_brouillon()
    ship_id = str(vaisseaux_df.at[index_vaisseau, "Numéro"]).strip().upper()

    if ship_id in VAISSEAUX_TYPE_VERROUILLE:
        return

    options = TYPES_TIE_EF if ship_id in {"E", "F"} else list(VAISSEAUX.keys())

    valeur_actuelle = str(vaisseaux_df.at[index_vaisseau, "Vaisseau"]).strip()
    if ship_id in {"E", "F"} and valeur_actuelle not in options:
        valeur_actuelle = TYPES_TIE_EF[0]
    nouveau_type = cycler_valeur(valeur_actuelle, options, delta)

    vaisseaux_df.at[index_vaisseau, "Vaisseau"] = nouveau_type
    mettre_a_jour_vaisseaux_brouillon(vaisseaux_df)
    st.rerun()


def appliquer_stats_vaisseau_unique(index_vaisseau):
    """Applique les stats par défaut à un seul vaisseau dans le brouillon."""
    vaisseaux_df = obtenir_vaisseaux_brouillon()
    type_vaisseau = str(vaisseaux_df.at[index_vaisseau, "Vaisseau"]).strip()

    if type_vaisseau in VAISSEAUX:
        defaults = VAISSEAUX[type_vaisseau]
        vaisseaux_df.at[index_vaisseau, "Coût"] = defaults["cout"]
        vaisseaux_df.at[index_vaisseau, "Coque"] = defaults["coque"]
        vaisseaux_df.at[index_vaisseau, "Boucliers"] = defaults["boucliers"]

    # Quand on remet les stats par défaut, on repart aussi sans chargement ni bonus.
    vaisseaux_df.at[index_vaisseau, "Chargement"] = 0
    vaisseaux_df.at[index_vaisseau, "Bonus"] = 0

    mettre_a_jour_vaisseaux_brouillon(vaisseaux_df)
    st.rerun()


def ajuster_stat_vaisseau(index_vaisseau, colonne, delta):
    """Change une valeur numérique de vaisseau avec + / -, sans sauvegarde immédiate."""
    vaisseaux_df = obtenir_vaisseaux_brouillon()

    valeur = float(vaisseaux_df.at[index_vaisseau, colonne])
    nouvelle_valeur = valeur + delta

    if colonne in ["Coût", "Chargement", "Coque", "Boucliers"]:
        nouvelle_valeur = max(0, nouvelle_valeur)

    if colonne in ["Coût", "Chargement", "Bonus", "Coque", "Boucliers"]:
        nouvelle_valeur = int(nouvelle_valeur)

    vaisseaux_df.at[index_vaisseau, colonne] = nouvelle_valeur
    mettre_a_jour_vaisseaux_brouillon(vaisseaux_df)
    st.rerun()


def afficher_toggle_simple(etiquette, valeur, key_base, action_moins, action_plus):
    """Affiche une ligne compacte avec flèche gauche, valeur, flèche droite."""
    # Le conteneur avec clé permet au CSS de garder les flèches et la valeur
    # sur une seule ligne sur Android, comme dans la page Pointage.
    with st.container(key=f"prep_control_{key_base}"):
        cols = st.columns([2.25, 0.55, 1.55, 0.55])
        cols[0].markdown(f"**{etiquette}**")

        if cols[1].button("‹", key=f"{key_base}_prev", use_container_width=True):
            action_moins()

        cols[2].markdown(f"<div class='toggle-value'>{html.escape(str(valeur))}</div>", unsafe_allow_html=True)

        if cols[3].button("›", key=f"{key_base}_next", use_container_width=True):
            action_plus()


def afficher_select_assignation_vaisseau(index_vaisseau, ship_id, proprietaire):
    """Affiche une liste de joueurs et conserve le choix dans le brouillon."""
    joueurs_options = [""] + joueurs_actuels()
    proprietaire = str(proprietaire).strip()

    # Conserve un ancien propriétaire dans la liste jusqu'à ce que le maître de jeu
    # choisisse de le remplacer, même si ce joueur a été retiré du tableau.
    if proprietaire and proprietaire not in joueurs_options:
        joueurs_options.append(proprietaire)

    index_actuel = joueurs_options.index(proprietaire) if proprietaire in joueurs_options else 0
    revision = st.session_state.get("vaisseaux_brouillon_revision", 0)
    with st.container(key=f"prep_ship_assignment_{cle_streamlit(ship_id)}"):
        st.markdown(
            "<div class='ship-assignment-label'>Joueur assigné</div>",
            unsafe_allow_html=True,
        )
        nouveau_proprietaire = st.selectbox(
            "Joueur assigné",
            options=joueurs_options,
            index=index_actuel,
            format_func=lambda valeur: valeur if valeur else "— Non assigné —",
            key=f"ship_owner_select_{revision}_{cle_streamlit(ship_id)}",
            label_visibility="collapsed",
        )

    if nouveau_proprietaire != proprietaire:
        assigner_joueur_vaisseau(index_vaisseau, nouveau_proprietaire)


def afficher_type_vaisseau_fixe(type_vaisseau, cle_ship):
    """Affiche un type fixe avec la même présentation que les types modifiables."""
    with st.container(key=f"prep_control_ship_type_locked_{cle_ship}"):
        cols = st.columns([2.25, 0.55, 1.55, 0.55])
        cols[0].markdown("**Type**")
        cols[2].markdown(
            f"<div class='toggle-value'>{html.escape(str(type_vaisseau))}</div>",
            unsafe_allow_html=True,
        )


def afficher_controle_stat_vaisseau(index_vaisseau, etiquette, colonne):
    """Affiche une ligne + / - pour une stat de vaisseau dans le brouillon."""
    vaisseaux_df = obtenir_vaisseaux_brouillon()
    valeur = int(float(vaisseaux_df.at[index_vaisseau, colonne]))
    cle = cle_streamlit(f"{index_vaisseau}_{colonne}")

    # Même principe que afficher_toggle_simple : le conteneur avec clé garde
    # le bouton -, la valeur et le bouton + sur une seule ligne sur téléphone.
    with st.container(key=f"prep_control_ship_stat_{cle}"):
        cols = st.columns([2.25, 0.55, 0.85, 0.55])
        cols[0].markdown(f"**{etiquette}**")

        if cols[1].button("−", key=f"ship_stat_minus_{cle}", use_container_width=True):
            ajuster_stat_vaisseau(index_vaisseau, colonne, -1)

        cols[2].markdown(f"<div class='stat-value'>{valeur}</div>", unsafe_allow_html=True)

        if cols[3].button("+", key=f"ship_stat_plus_{cle}", use_container_width=True):
            ajuster_stat_vaisseau(index_vaisseau, colonne, 1)


def afficher_input_chargement_vaisseau(index_vaisseau, cle_ship):
    """Affiche le chargement comme champ numérique, sans sauvegarde immédiate."""
    vaisseaux_df = obtenir_vaisseaux_brouillon()
    valeur_actuelle = int(float(vaisseaux_df.at[index_vaisseau, "Chargement"]))

    # La valeur fait partie de la clé pour que le champ se mette à jour
    # après un bouton Stats par défaut, sans modifier st.session_state après coup.
    key = f"ship_chargement_input_{cle_ship}_{valeur_actuelle}"

    cols = st.columns([2.25, 1.95])
    cols[0].markdown("**Chargement**")

    nouveau_chargement = cols[1].number_input(
        "Chargement",
        min_value=0,
        step=1,
        value=valeur_actuelle,
        key=key,
        label_visibility="collapsed",
        help="Entre directement le chargement. Le changement reste en brouillon jusqu'à la sauvegarde.",
    )

    nouveau_chargement = int(nouveau_chargement)

    if nouveau_chargement != valeur_actuelle:
        vaisseaux_df = obtenir_vaisseaux_brouillon()
        vaisseaux_df.at[index_vaisseau, "Chargement"] = nouveau_chargement
        mettre_a_jour_vaisseaux_brouillon(vaisseaux_df)


def calculer_detail_pointage_joueur(joueur):
    """Crée un log détaillé du calcul du pointage pour un joueur."""
    joueur = str(joueur).strip()
    joueur_clean = nom_normalise(joueur)

    vaisseaux_df = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())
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

        cout = float(ship_row.get("Coût", 0) or 0)
        chargement = float(ship_row.get("Chargement", 0) or 0)
        bonus = float(ship_row.get("Bonus", 0) or 0)
        coque = float(ship_row.get("Coque", 0) or 0)
        boucliers = float(ship_row.get("Boucliers", 0) or 0)

        force = calculer_force(cout, chargement, bonus)
        valeur_marginale = calculer_valeur_marginale(force, coque, boucliers)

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


def afficher_log_detail_pointage(joueur_nom):
    """Affiche les détails du calcul sous forme de log lisible."""
    detail = calculer_detail_pointage_joueur(joueur_nom)

    lignes_html = [
        "<div class='calc-log'>",
        f"<div class='calc-log-title'>Détail du calcul — {html.escape(joueur_nom)}</div>",
        "<div class='calc-log-line'>Formule : points individuels = attaques infligées − dommages reçus + bonus PV.</div>",
        "<div class='calc-log-section'>Points gagnés</div>",
    ]

    if detail["gains"]:
        for ligne in detail["gains"]:
            lignes_html.append(f"<div class='calc-log-line'>• {html.escape(ligne)}</div>")
    else:
        lignes_html.append("<div class='calc-log-line'>• Aucune touche infligée par ce joueur.</div>")

    lignes_html.append("<div class='calc-log-section'>Points perdus</div>")

    if detail["pertes"]:
        for ligne in detail["pertes"]:
            lignes_html.append(f"<div class='calc-log-line'>• {html.escape(ligne)}</div>")
    else:
        lignes_html.append("<div class='calc-log-line'>• Aucun dommage reçu par ce joueur.</div>")

    bonus_pv = detail["bonus_pv"]
    lignes_html.extend([
        "<div class='calc-log-section'>Bonus</div>",
        f"<div class='calc-log-line'>• {html.escape(joueur_nom)} gagne {bonus_pv} PV bonus de mission.</div>",
        "<div class='calc-log-total'>",
        f"Total : {detail['total_gagne']:.2f} − {detail['total_perdu']:.2f} + {bonus_pv} = {detail['total_individuel']:.2f} PV individuels.",
        "</div>",
        "</div>",
    ])

    st.markdown("".join(lignes_html), unsafe_allow_html=True)



def calculer_etat_vaisseau(ship_row, touches_df: pd.DataFrame) -> dict:
    """Calcule la vie restante d'un vaisseau selon les touches reçues."""
    ship_id = str(ship_row.get("Numéro", "")).strip()
    coque = float(ship_row.get("Coque", 0) or 0)
    boucliers = float(ship_row.get("Boucliers", 0) or 0)
    points_de_vie_total = coque + boucliers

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
                    dommages_recus += (
                        touches_contre_ce_vaisseau
                        * valeur_marginale
                        * FACTEUR_PENALITE_DOMMAGES
                    )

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

if "confirm_sauvegarde_manuelle" not in st.session_state:
    st.session_state.confirm_sauvegarde_manuelle = False

if "detail_joueur_selectionne" not in st.session_state:
    st.session_state.detail_joueur_selectionne = None

if "vaisseaux_brouillon" not in st.session_state:
    st.session_state.vaisseaux_brouillon = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())

if "vaisseaux_brouillon_modifie" not in st.session_state:
    st.session_state.vaisseaux_brouillon_modifie = False

if "vaisseaux_brouillon_revision" not in st.session_state:
    st.session_state.vaisseaux_brouillon_revision = 0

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

        if not st.session_state.confirm_sauvegarde_manuelle:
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
        st.sidebar.error("Connexion Google Sheets impossible.")
        st.sidebar.caption("Vérifie les secrets Streamlit, le nom du Google Sheet et le partage avec le service account.")
        st.sidebar.write(e)


# -----------------------------------
# Page 1: Préparation de jeu
# -----------------------------------
if page == "Préparation de jeu":
    st.header("Préparation de jeu")

    st.subheader("Joueurs")
    st.write(
        "Entre les noms des joueurs, puis utilise les flèches pour changer l'équipe. "
        "Les flèches évitent d'avoir à entrer les numéros d'équipe au clavier."
    )

    joueurs_base = remplir_equipes_manquantes(st.session_state.joueurs)
    joueurs_noms_base = joueurs_base[["Joueur"]].copy()

    with st.form("form_joueurs"):
        joueurs_temp = st.data_editor(
            joueurs_noms_base,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            column_config={
                "Joueur": st.column_config.TextColumn("Joueur", required=False),
            },
            key="joueurs_editor",
        )

        enregistrer_joueurs = st.form_submit_button("Mettre à jour la liste des joueurs")

    if enregistrer_joueurs:
        st.session_state.joueurs = mettre_a_jour_liste_joueurs(joueurs_temp)
        synchroniser_table_touches()
        sauvegarder_auto("Joueurs enregistrés et sauvegardés dans Google Sheets.")
        st.rerun()

    joueurs_courants = remplir_equipes_manquantes(st.session_state.joueurs.copy())

    if joueurs_courants.empty or joueurs_courants["Joueur"].dropna().astype(str).str.strip().eq("").all():
        st.info("Ajoute au moins un joueur dans le tableau ci-dessus.")
    else:
        st.markdown("**Équipes des joueurs**")

        for _, joueur_row in joueurs_courants.iterrows():
            joueur = str(joueur_row["Joueur"]).strip()
            if not joueur:
                continue

            equipe = int(joueur_row["Équipe"])
            cle_joueur = cle_streamlit(joueur)

            with st.container(border=True, key=f"prep_player_card_{cle_joueur}"):
                st.markdown(
                    f"<div class='prep-card-title'>{html.escape(joueur)}</div>"
                    f"<div class='prep-card-subtitle'>Changer l'équipe avec les flèches.</div>",
                    unsafe_allow_html=True,
                )

                afficher_toggle_simple(
                    "Équipe",
                    equipe,
                    f"player_team_{cle_joueur}",
                    lambda joueur=joueur: ajuster_equipe_joueur(joueur, -1),
                    lambda joueur=joueur: ajuster_equipe_joueur(joueur, 1),
                )

    st.divider()

    st.subheader("Vaisseaux")
    st.write(
        "Une carte par vaisseau, de A à K. Les changements restent en brouillon. "
        "Quand tu as terminé, clique sur Appliquer et sauvegarder les vaisseaux."
    )

    # Le brouillon permet de faire plusieurs changements sans sauvegarder après chaque bouton.
    vaisseaux_base = obtenir_vaisseaux_brouillon()
    if st.session_state.vaisseaux_brouillon_modifie:
        st.warning("Changements de vaisseaux non sauvegardés. Les calculs seront mis à jour quand tu cliqueras sur Appliquer et sauvegarder les vaisseaux.")

    for idx, ship_row in vaisseaux_base.iterrows():
        ship_id = str(ship_row["Numéro"]).strip()
        proprietaire = str(ship_row["Joueurs"]).strip()
        type_vaisseau = str(ship_row["Vaisseau"]).strip()
        cle_ship = cle_streamlit(f"{idx}_{ship_id}")

        if ship_id in {"E", "F"} and type_vaisseau not in TYPES_TIE_EF:
            type_vaisseau = TYPES_TIE_EF[0]
            vaisseaux_base.at[idx, "Vaisseau"] = type_vaisseau
            mettre_a_jour_vaisseaux_brouillon(vaisseaux_base)

        with st.container(border=True, key=f"prep_ship_card_{cle_ship}"):
            st.markdown(
                f"<div class='prep-card-title'>Vaisseau {html.escape(ship_id)}</div>",
                unsafe_allow_html=True,
            )

            afficher_select_assignation_vaisseau(idx, ship_id, proprietaire)

            if ship_id in VAISSEAUX_TYPE_VERROUILLE:
                afficher_type_vaisseau_fixe(type_vaisseau, cle_ship)
            else:
                afficher_toggle_simple(
                    "Type",
                    type_vaisseau,
                    f"ship_type_{cle_ship}",
                    lambda idx=idx: ajuster_type_vaisseau(idx, -1),
                    lambda idx=idx: ajuster_type_vaisseau(idx, 1),
                )

            if st.button("Stats par défaut", key=f"stats_defaut_{cle_ship}", use_container_width=True):
                appliquer_stats_vaisseau_unique(idx)

            st.markdown("**Valeurs du vaisseau**")

            afficher_controle_stat_vaisseau(idx, "Valeur de base du vaisseau", "Coût")
            afficher_controle_stat_vaisseau(idx, "Bonus", "Bonus")
            afficher_controle_stat_vaisseau(idx, "Coque", "Coque")
            afficher_controle_stat_vaisseau(idx, "Boucliers", "Boucliers")
            afficher_input_chargement_vaisseau(idx, cle_ship)

    st.markdown("---")

    col_save, col_reset = st.columns(2)
    with col_save:
        if st.button("Appliquer et sauvegarder les vaisseaux", type="primary", use_container_width=True):
            enregistrer_vaisseaux_brouillon()
    with col_reset:
        if st.button("Annuler les changements de vaisseaux", type="secondary", use_container_width=True):
            reinitialiser_vaisseaux_brouillon()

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
                    afficher_resume_vaisseaux_joueur(attaquant, vaisseaux_assignes, touches_actuelles)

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

        vaisseaux_resume_df = nettoyer_vaisseaux(st.session_state.vaisseaux.copy())
        touches_resume_df = st.session_state.touches.copy()
        touches_resume_df.index = touches_resume_df.index.astype(str).str.strip()
        touches_resume_df.columns = [str(col).strip() for col in touches_resume_df.columns]

        # Mobile-friendly cards with a clear rank badge
        for _, row in affichage_df.iterrows():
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
            equipe_html = html.escape(str(int(row["Équipe"])))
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
                f'<div class="score-big">{points_equipe:.2f} pts équipe</div>',
                '<div class="small-muted">',
                f'Points individuels : {points_individuels:.2f}<br>',
                f'Attaques infligées : {points_attaque:.2f}<br>',
                f'Dommages reçus : {dommages_recus:.2f}<br>',
                f'Bonus PV : {bonus_pv}<br>',
                f'Crédits : {credits_html} &nbsp; | &nbsp; XP : {xp_html}',
                '</div>',
                resume_vaisseaux_html,
                '</div>',
            ])

            st.markdown(carte_html, unsafe_allow_html=True)

            cle_joueur = cle_streamlit(joueur_nom)
            selection_actuelle = st.session_state.detail_joueur_selectionne
            texte_bouton = "Masquer détails" if selection_actuelle == joueur_nom else "Détails du calcul"

            detail_cols = st.columns([0.62, 1.38])
            with detail_cols[0]:
                if st.button(texte_bouton, key=f"details_calc_{cle_joueur}", use_container_width=True):
                    if st.session_state.detail_joueur_selectionne == joueur_nom:
                        st.session_state.detail_joueur_selectionne = None
                    else:
                        st.session_state.detail_joueur_selectionne = joueur_nom
                    st.rerun()

            if st.session_state.detail_joueur_selectionne == joueur_nom:
                afficher_log_detail_pointage(joueur_nom)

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
                    "Équipe": st.column_config.NumberColumn("Équipe", width="small"),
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
