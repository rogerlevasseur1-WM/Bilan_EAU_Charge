import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import datetime
import io

# --- 1. CONFIGURATION DE LA PAGE ---
st.set_page_config(layout="wide", page_title="Simulateur Bilan Hydrique & Charges V26")

# --- 2. CSS "INVISIBLE" POUR L'IMPRESSION ---
st.markdown("""
<style>
@media print {
    [data-testid="stSidebar"] { display: none; }
    [data-testid="stHeader"] { display: none; }
    .stButton { display: none; }
    div[data-testid="stToolbar"] { display: none; }
    .stTabs [data-baseweb="tab-list"] { display: none; }
    .block-container { padding-top: 1rem; }
}
.report-box {
    background-color: #f8f9fa;
    border: 1px solid #dee2e6;
    border-radius: 5px;
    padding: 10px;
    margin-bottom: 10px;
}
.report-label {
    font-size: 0.85rem;
    color: #6c757d;
    text-transform: uppercase;
    font-weight: 600;
}
.report-value {
    font-size: 1.05rem;
    font-weight: bold;
    color: #212529;
}
.report-unit {
    font-size: 0.85rem;
    color: #495057;
    font-weight: normal;
}
</style>
""", unsafe_allow_html=True)

st.title("💧 Simulateur Bilan Hydrique & Charges V26")
st.caption("Version 26 : Multi-zones évolutives, Capacité dynamique & Contaminants 100 % personnalisables")

# --- 3. INITIALISATION MÉMOIRE ---
if 'mc_done' not in st.session_state: st.session_state['mc_done'] = False
if 'mc_results' not in st.session_state: st.session_state['mc_results'] = {}
if 'main_results' not in st.session_state: st.session_state['main_results'] = None

# --- 4. BARRE LATÉRALE (PARAMÈTRES GLOBAUX) ---
with st.sidebar:
    st.markdown("---")
    st.header("💾 Projet (Excel)")

    uploaded_xlsx = st.file_uploader("Charger un projet (.xlsx)", type=["xlsx"])
    if uploaded_xlsx is not None and st.button("Appliquer le fichier chargé"):
         try:
             data_xls = import_project_from_excel(uploaded_xlsx)
             st.session_state["loaded_excel"] = data_xls
             st.success("Projet chargé ! Vérifiez les onglets.")
             st.rerun()
         except Exception as e:
             st.error(f"Erreur de lecture : {e}")
             
    st.header("1. Paramètres du Projet")
    nom_projet = st.text_input("Nom du Projet", "Mine Site Nord")
    annee_depart = st.number_input("Année de départ", value=2026, step=1)
    horizon_annees = st.slider("Horizon de simulation (ans)", 5, 60, 20)
    
    st.subheader("Bassin de Rétention Principal")
    vol_min = st.number_input("Volume min. hiver (m³)", value=91712)
    seuil_debordement = st.number_input("Seuil Débordement (m³)", value=330000)
    surface_plan_eau = st.number_input("Surface Plan d'Eau (m²)", value=20000)
    
    st.subheader("Neige & Fonte")
    melt_rate = st.number_input("Coeff. Fonte (mm/°C/jour)", value=4.0)
    
    st.markdown("---")
    autres_apports = st.number_input("Autres apports fixes (m³/j)", value=0)
    autres_pertes = st.number_input("Autres pertes fixes (m³/j)", value=452)
    
    st.subheader("Période Traitement")
    mois_options = {"Jan": 1, "Fév": 2, "Mar": 3, "Avr": 4, "Mai": 5, "Juin": 6, "Juil": 7, "Août": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Déc": 12}
    c1, c2 = st.columns(2)
    debut_trait_nom = c1.selectbox("Début", list(mois_options.keys()), index=3)
    fin_trait_nom = c2.selectbox("Fin", list(mois_options.keys()), index=10)
    debut_trait = mois_options[debut_trait_nom]
    fin_trait = mois_options[fin_trait_nom]

    st.header("2. Météo")
    majoration_pluie = st.slider("Ajustement Pluie (%)", -50, 50, 0)
    
    default_data = {
        "Mois": ["Jan", "Fév", "Mar", "Avr", "Mai", "Juin", "Juil", "Août", "Sep", "Oct", "Nov", "Déc"],
        "Pluie (mm)": [43.0, 30.2, 41.0, 46.7, 67.5, 86.4, 105.1, 85.8, 94.4, 75.0, 60.7, 46.2],
        "Evap (mm/j)": [0.0, 0.0, 0.0, 1.0, 3.0, 4.5, 4.5, 3.5, 2.0, 1.0, 0.0, 0.0],
        "Temp (°C)": [-10.0, -8.0, -2.0, 5.0, 12.0, 17.0, 20.0, 19.0, 14.0, 7.0, 0.5, -6.0]
    }
    with st.expander("📝 Éditer Données Mensuelles", expanded=False):
        edited_meteo = st.data_editor(pd.DataFrame(default_data), hide_index=True)

    facteur_pluie = 1 + (majoration_pluie / 100)
    MOYENNES_PLUIE = edited_meteo["Pluie (mm)"].values * facteur_pluie
    MOYENNES_EVAP = edited_meteo["Evap (mm/j)"].values
    MOYENNES_TEMP = edited_meteo["Temp (°C)"].values

# --- 5. FONCTIONS UTILITAIRES ---
def get_surface_zone_par_annee(row, annee):
    a_deb = int(row["Année Début"])
    a_fin = int(row["Année Fin"])
    s_deb = float(row["Surface Début (ha)"]) * 10000.0
    s_fin = float(row["Surface Fin (ha)"]) * 10000.0
    
    if annee < a_deb:
        return 0.0
    if a_fin <= a_deb or annee >= a_fin:
        return s_fin
    ratio = (annee - a_deb) / (a_fin - a_deb)
    return s_deb + ratio * (s_fin - s_deb)

def get_capacite_traitement_par_annee(df_cap, annee):
    df_sorted = df_cap.sort_values("Année")
    actives = df_sorted[df_sorted["Année"] <= annee]
    if actives.empty:
        return 0.0
    return float(actives.iloc[-1]["Capacité (m³/j)"])
    
def export_project_to_excel(meta_dict, df_meteo, df_cont, df_zones, df_cap):
    """Génère un classeur Excel (.xlsx) en mémoire contenant tout le projet."""
    buffer = io.BytesIO()
    df_meta = pd.DataFrame([
        {"Paramètre": k, "Valeur": v} for k, v in meta_dict.items()
    ])
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df_meta.to_excel(writer, sheet_name="Parametres", index=False)
        df_meteo.to_excel(writer, sheet_name="Meteo", index=False)
        df_cont.to_excel(writer, sheet_name="Contaminants", index=False)
        df_zones.to_excel(writer, sheet_name="Zones", index=False)
        df_cap.to_excel(writer, sheet_name="Capacite", index=False)
    return buffer.getvalue()

def import_project_from_excel(uploaded_file):
    """Lit un classeur Excel sauvegardé et retourne les tables du projet."""
    xls = pd.ExcelFile(uploaded_file, engine="openpyxl")
    sheets = {name: pd.read_excel(xls, sheet_name=name) for name in xls.sheet_names}
    return sheets
# --- 6. MOTEUR DE CALCUL GÉNÉRIQUE (HYDRO + N CONTAMINANTS) ---
def run_simulation(years, df_zones, df_cap, contaminants_list, start_year=2026, seed=None):
    if seed is not None:
        np.random.seed(seed)
        
    start_date = pd.to_datetime(f"{start_year}-01-01")
    dates = pd.date_range(start=start_date, periods=years*365, freq="D")
    n_days = len(dates)
    months_idx = dates.month - 1
    years_arr = dates.year
    
    # Météo stochastique quotidienne
    daily_avg_rain = np.array([MOYENNES_PLUIE[m] / 30.0 for m in months_idx])
    precip_brute_mm = np.random.exponential(scale=daily_avg_rain, size=n_days)
    temp_base = np.array([MOYENNES_TEMP[m] for m in months_idx])
    temp_simulee = temp_base + np.random.normal(0, 3, n_days)
    evap_simulee_mm = np.array([MOYENNES_EVAP[m] for m in months_idx])
    
    unique_years = np.unique(years_arr)
    zones_list = df_zones.to_dict('records')
    
    # Pré-calcul annuel
    surface_totale_par_an = {}
    surface_eff_par_an = {}
    cap_par_an = {}
    fact_cont_par_an = {c: {} for c in contaminants_list}
    
    # Suivi cumulatif par secteur et par contaminant
    charge_zone = {c: {z["Zone"]: 0.0 for z in zones_list} for c in contaminants_list}
    
    for y in unique_years:
        s_tot = 0.0
        s_eff = 0.0
        f_dict = {c: 0.0 for c in contaminants_list}
        for z in zones_list:
            s_m2 = get_surface_zone_par_annee(z, y)
            s_e = s_m2 * float(z["Coeff. C"])
            s_tot += s_m2
            s_eff += s_e
            for c in contaminants_list:
                col_name = f"{c} (mg/L)"
                val_mgL = float(z.get(col_name, 0.0) or 0.0)
                f_dict[c] += (s_e / 1000.0) * (val_mgL / 1000.0)
        surface_totale_par_an[y] = s_tot
        surface_eff_par_an[y] = s_eff
        for c in contaminants_list:
            fact_cont_par_an[c][y] = f_dict[c]
        cap_par_an[y] = get_capacite_traitement_par_annee(df_cap, y)

    # Tableaux de sortie hydraulique
    vol_eau = np.zeros(n_days)
    vol_traite = np.zeros(n_days)
    stock_neige = np.zeros(n_days)
    apports_bv = np.zeros(n_days)
    cap_active = np.zeros(n_days)
    surface_active_ha = np.zeros(n_days)
    
    # Tableaux de sortie dynamiques par contaminant
    conc_arrays = {c: np.zeros(n_days) for c in contaminants_list}
    charge_arrays = {c: np.zeros(n_days) for c in contaminants_list}
    mass_current = {c: 0.0 for c in contaminants_list}
    
    current_vol = float(vol_min)
    current_snowpack = 0.0
    overflow_count = 0
    
    for i in range(n_days):
        y = years_arr[i]
        m = months_idx[i] + 1
        t = temp_simulee[i]
        p = precip_brute_mm[i]
        
        eau_liquide = 0.0
        if t <= 0:
            current_snowpack += p
        else:
            eau_liquide += p
            fonte = min(current_snowpack, t * melt_rate)
            current_snowpack -= fonte
            eau_liquide += fonte
        stock_neige[i] = current_snowpack

        s_eff = surface_eff_par_an[y]
        s_tot = surface_totale_par_an[y]
        cap_jour = cap_par_an[y]
        
        apport_ruiss = (eau_liquide / 1000.0) * s_eff
        apport_plan_eau = (eau_liquide / 1000.0) * surface_plan_eau
        apport = apport_ruiss + apport_plan_eau + autres_apports
        
        evap_jour = (evap_simulee_mm[i] / 1000.0) * surface_plan_eau
        perte_autre = autres_pertes
        
        # Mise à jour volume avant traitement
        current_vol += (apport - evap_jour - perte_autre)
        if current_vol < 0: current_vol = 0.0
        
        # Traitement
        traitement = 0.0
        if debut_trait <= m <= fin_trait:
            surplus = max(0.0, current_vol - vol_min)
            traitement = min(cap_jour, surplus)
            
        # Mise à jour dynamique des N contaminants (CSTR)
        for c in contaminants_list:
            mass_current[c] += eau_liquide * fact_cont_par_an[c][y]
            if current_vol > 0:
                c_mgL = (mass_current[c] / current_vol) * 1000.0
            else:
                c_mgL = 0.0
            out_kg = traitement * (c_mgL / 1000.0)
            mass_current[c] = max(0.0, mass_current[c] - out_kg)
            conc_arrays[c][i] = c_mgL
            charge_arrays[c][i] = out_kg
            
        # Suivi cumulatif par secteur
        if eau_liquide > 0:
            for z in zones_list:
                s_e_z = get_surface_zone_par_annee(z, y) * float(z["Coeff. C"])
                q_z = (eau_liquide / 1000.0) * s_e_z
                for c in contaminants_list:
                    val_mgL = float(z.get(f"{c} (mg/L)", 0.0) or 0.0)
                    charge_zone[c][z["Zone"]] += q_z * (val_mgL / 1000.0)
        
        current_vol = max(0.0, current_vol - traitement)
        if current_vol > seuil_debordement: overflow_count += 1
            
        vol_eau[i] = current_vol
        vol_traite[i] = traitement
        apports_bv[i] = apport_ruiss
        cap_active[i] = cap_jour
        surface_active_ha[i] = s_tot / 10000.0
        
    data_out = {
        "Date": dates,
        "Année": years_arr,
        "Volume": vol_eau,
        "Traitement": vol_traite,
        "Neige": stock_neige,
        "Apport_BV": apports_bv,
        "Capacite_Active": cap_active,
        "Surface_Totale_ha": surface_active_ha,
    }
    for c in contaminants_list:
        data_out[f"CONC_{c}"] = conc_arrays[c]
        data_out[f"CHARGE_{c}"] = charge_arrays[c]
    df_out = pd.DataFrame(data_out)
    
    # Tableau récapitulatif annuel moyen par secteur (kg/an)
    rows_zc = []
    for z in zones_list:
        row_dict = {"Secteur": z["Zone"]}
        for c in contaminants_list:
            row_dict[f"{c} (kg/an)"] = charge_zone[c][z["Zone"]] / years
        rows_zc.append(row_dict)
    df_zones_charges = pd.DataFrame(rows_zc)
    
    return df_out, overflow_count, df_zones_charges

# --- 7. INTERFACE PRINCIPALE ---
tab_bilan, tab_idf = st.tabs(["🌊 Bilan Hydrique & Charges", "⛈️ Gestion des Crues (IDF)"])

with tab_bilan:
    subtab_config, subtab_sim, subtab_charges, subtab_stress, subtab_report = st.tabs([
        "1. Contaminants, Zones & Capacité",
        "2. Simulation Eau",
        "3. Charges & Qualité",
        "4. Stress Test (Monte Carlo)",
        "5. Rapport Final"
    ])
    
    # --- A. CONFIGURATION DYNAMIQUE ---
    with subtab_config:
        st.markdown("#### 🧪 1. Catalogue des Contaminants (Dynamique)")
        st.caption("Ajoutez ou supprimez n'importe quel paramètre (ex. Cu, Ni, Zn, Fe, As, NO₃-N, SO₄, Phosphore). Les colonnes du tableau des zones et les graphiques s'ajustent automatiquement.")
        
        default_cont = pd.DataFrame([
            {"Paramètre": "MES", "Seuil cible (mg/L)": 15.0},
            {"Paramètre": "NH₃-N", "Seuil cible (mg/L)": 5.0},
            {"Paramètre": "NO₃-N", "Seuil cible (mg/L)": 10.0},
            {"Paramètre": "Cu", "Seuil cible (mg/L)": 0.3},
            {"Paramètre": "Zn", "Seuil cible (mg/L)": 0.5},
        ])
        edited_cont = st.data_editor(
            default_cont,
            num_rows="dynamic",
            use_container_width=True,
            key="editor_contaminants",
            column_config={
                "Seuil cible (mg/L)": st.column_config.NumberColumn(min_value=0.0, step=0.1, format="%.3f"),
            }
        )
        
        # Nettoyage de la liste active des contaminants
        contaminants_actifs = [str(x).strip() for x in edited_cont["Paramètre"].dropna().tolist() if str(x).strip() != ""]
        seuils_cont = {}
        for _, r in edited_cont.iterrows():
            nom_c = str(r["Paramètre"]).strip()
            if nom_c:
                seuils_cont[nom_c] = float(r["Seuil cible (mg/L)"] or 0.0)
        
        st.divider()
        st.markdown("#### 🗺️ 2. Zones du Bassin Versant & Concentrations par Secteur")
        st.caption("Définissez l'évolution des superficies dans le temps et les concentrations moyennes de ruissellement (mg/L) pour chaque contaminant actif.")
        
        base_zones = [
            {"Zone": "Fosse principale", "Année Début": annee_depart, "Année Fin": annee_depart + 10, "Surface Début (ha)": 25.0, "Surface Fin (ha)": 65.0, "Coeff. C": 0.90},
            {"Zone": "Halde à stériles", "Année Début": annee_depart, "Année Fin": annee_depart + 12, "Surface Début (ha)": 15.0, "Surface Fin (ha)": 55.0, "Coeff. C": 0.70},
            {"Zone": "Aire de minerai / Usine", "Année Début": annee_depart, "Année Fin": annee_depart + 1, "Surface Début (ha)": 12.0, "Surface Fin (ha)": 12.0, "Coeff. C": 0.85},
            {"Zone": "Secteur naturel / Non touché", "Année Début": annee_depart, "Année Fin": annee_depart + 15, "Surface Début (ha)": 118.0, "Surface Fin (ha)": 38.0, "Coeff. C": 0.35},
        ]
        # Valeurs par défaut réalistes pour quelques noms courants
        defaults_mgL = {
            "MES": [80.0, 45.0, 60.0, 5.0],
            "NH₃-N": [12.0, 4.0, 8.0, 0.2],
            "NO₃-N": [18.0, 6.0, 5.0, 0.5],
            "Cu": [0.4, 0.8, 0.5, 0.01],
            "Zn": [0.6, 1.5, 0.7, 0.02],
        }
        df_zones_init = pd.DataFrame(base_zones)
        for c in contaminants_actifs:
            col_name = f"{c} (mg/L)"
            if c in defaults_mgL:
                df_zones_init[col_name] = defaults_mgL[c]
            else:
                df_zones_init[col_name] = 0.0
        
        col_cfg = {
            "Coeff. C": st.column_config.NumberColumn(min_value=0.0, max_value=1.0, step=0.05, format="%.2f"),
            "Année Début": st.column_config.NumberColumn(step=1, format="%d"),
            "Année Fin": st.column_config.NumberColumn(step=1, format="%d"),
        }
        for c in contaminants_actifs:
            col_cfg[f"{c} (mg/L)"] = st.column_config.NumberColumn(min_value=0.0, step=0.1, format="%.2f")
            
        edited_zones = st.data_editor(
            df_zones_init,
            num_rows="dynamic",
            use_container_width=True,
            key="editor_zones",
            column_config=col_cfg
        )
        
        st.divider()
        st.markdown("#### ⚙️ 3. Évolution de la Capacité de Traitement (Paliers)")
        default_cap = pd.DataFrame([
            {"Année": annee_depart, "Capacité (m³/j)": 3500, "Note": "Phase 1 - Initial"},
            {"Année": annee_depart + 5, "Capacité (m³/j)": 5000, "Note": "Phase 2 - Ajout module"},
            {"Année": annee_depart + 10, "Capacité (m³/j)": 6500, "Note": "Phase 3 - Agrandissement"},
        ])
        edited_cap = st.data_editor(
            default_cap,
            num_rows="dynamic",
            use_container_width=True,
            key="editor_cap",
            column_config={
                "Année": st.column_config.NumberColumn(step=1, format="%d"),
                "Capacité (m³/j)": st.column_config.NumberColumn(step=100, format="%d"),
            }
        )

        annees_apercu = list(range(annee_depart, annee_depart + horizon_annees + 1))
        fig_evol = make_subplots(specs=[[{"secondary_y": True}]])
        for _, row in edited_zones.iterrows():
            surfs_ha = [get_surface_zone_par_annee(row, y) / 10000.0 for y in annees_apercu]
            fig_evol.add_trace(go.Bar(x=annees_apercu, y=surfs_ha, name=f"{row['Zone']} (ha)"), secondary_y=False)
        caps_apercu = [get_capacite_traitement_par_annee(edited_cap, y) for y in annees_apercu]
        fig_evol.add_trace(go.Scatter(x=annees_apercu, y=caps_apercu, name="Capacité traitement (m³/j)", mode="lines+markers", line=dict(color="black", width=3, shape="hv")), secondary_y=True)
        fig_evol.update_layout(barmode="stack", height=380, title="Aperçu : Surfaces par zone & Capacité de traitement", legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1))
        fig_evol.update_yaxes(title_text="Surface totale (ha)", secondary_y=False)
        fig_evol.update_yaxes(title_text="Capacité traitement (m³/j)", secondary_y=True)
        st.plotly_chart(fig_evol, use_container_width=True)

        st.divider()
        st.markdown("#### 💾 Sauvegarder la configuration du projet")
        meta_export = {
            "nom_projet": nom_projet,
            "annee_depart": annee_depart,
            "horizon_annees": horizon_annees,
            "vol_min": vol_min,
            "seuil_debordement": seuil_debordement,
            "surface_plan_eau": surface_plan_eau,
            "melt_rate": melt_rate,
            "autres_apports": autres_apports,
            "autres_pertes": autres_pertes,
            "debut_trait_nom": debut_trait_nom,
            "fin_trait_nom": fin_trait_nom,
            "majoration_pluie": majoration_pluie,
        }
        excel_bytes = export_project_to_excel(
            meta_export, edited_meteo, edited_cont, edited_zones, edited_cap
        )
        st.download_button(
            label="📥 Télécharger le projet (.xlsx)",
            data=excel_bytes,
            file_name=f"{nom_projet.replace(' ', '_')}_Bilan_EAU.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    # --- B. SIMULATION PRINCIPALE ---
    with subtab_sim:
        st.markdown(f"#### 🚀 Simulation Dynamique Eau & Charges ({horizon_annees} ans)")
        if st.button("Lancer Simulation", type="primary"):
            if len(contaminants_actifs) == 0:
                st.warning("Ajoutez au moins un contaminant dans l'onglet 1.")
            else:
                with st.spinner('Calcul hydraulique et bilan de masse en cours...'):
                    df_res, jours_debord, df_zc = run_simulation(
                        years=horizon_annees,
                        df_zones=edited_zones,
                        df_cap=edited_cap,
                        contaminants_list=contaminants_actifs,
                        start_year=annee_depart
                    )
                    kpi_cont = {}
                    for c in contaminants_actifs:
                        kpi_cont[c] = {
                            "max_mgL": float(df_res[f"CONC_{c}"].max()),
                            "charge_an": float(df_res[f"CHARGE_{c}"].sum() / horizon_annees),
                            "seuil": seuils_cont.get(c, 0.0)
                        }
                    st.session_state['main_results'] = {
                        "vol_max": df_res["Volume"].max(),
                        "vol_moy_an": df_res["Traitement"].sum() / horizon_annees,
                        "jours_debord": jours_debord,
                        "surface_fin_ha": df_res["Surface_Totale_ha"].iloc[-1],
                        "cap_fin": df_res["Capacite_Active"].iloc[-1],
                        "contaminants": list(contaminants_actifs),
                        "kpi_cont": kpi_cont,
                        "df": df_res,
                        "df_zones_charges": df_zc
                    }
        
        res = st.session_state['main_results']
        if res:
            df = res['df']
            fig = make_subplots(specs=[[{"secondary_y": True}]])
            fig.add_trace(go.Scatter(x=df["Date"], y=df["Volume"], name="Volume bassin (m³)", line=dict(color='#3498db')), secondary_y=False)
            fig.add_trace(go.Scatter(x=df["Date"], y=df["Neige"], name="Neige (mm)", line=dict(color='#bdc3c7'), fill='tozeroy', opacity=0.4), secondary_y=True)
            fig.add_hline(y=seuil_debordement, line_color="red", line_dash="dash", annotation_text="Seuil Débordement", secondary_y=False)
            fig.update_layout(height=480, title=f"Évolution du volume d'eau — {nom_projet} ({annee_depart}–{annee_depart+horizon_annees})", margin=dict(l=20, r=20, t=40, b=20))
            st.plotly_chart(fig, use_container_width=True)
            c1, c2, c3, c4 = st.columns(4)
            c1.info(f"Vol Max: {res['vol_max']:,.0f} m³")
            c2.info(f"Moy. Traitée: {res['vol_moy_an']:,.0f} m³/an")
            c3.info(f"Surface Finale: {res['surface_fin_ha']:,.1f} ha")
            if res['jours_debord'] > 0:
                c4.error(f"Débordements: {res['jours_debord']} jours")
            else:
                c4.success("Débordements: 0 jours")
        else:
            st.info("Cliquez sur **Lancer Simulation** pour générer le bilan d'eau et le bilan de masse.")

    # --- C. CHARGES & QUALITÉ PAR SECTEUR ---
    with subtab_charges:
        res = st.session_state['main_results']
        if res:
            df = res['df']
            df_zc = res['df_zones_charges']
            conts = res['contaminants']
            
            st.markdown("#### 🧪 Concentrations dans le bassin (mg/L) — Mélange complet (CSTR)")
            param_choix = st.selectbox("Sélectionner le contaminant à visualiser", conts)
            
            col_c = f"CONC_{param_choix}"
            col_q = f"CHARGE_{param_choix}"
            seuil_val = res['kpi_cont'][param_choix]['seuil']
            
            fig_c = go.Figure()
            fig_c.add_trace(go.Scatter(x=df["Date"], y=df[col_c], name=f"{param_choix} (mg/L)", line=dict(color="#2980b9")))
            if seuil_val > 0:
                fig_c.add_hline(y=seuil_val, line_color="red", line_dash="dash", annotation_text=f"Seuil ({seuil_val} mg/L)")
            fig_c.update_layout(height=350, title=f"Concentration {param_choix} dans le bassin (mg/L)", margin=dict(l=20, r=20, t=40, b=20))
            st.plotly_chart(fig_c, use_container_width=True)
            
            st.markdown(f"#### 🏭 Charge massique envoyée à l'usine de traitement ({param_choix}, kg/jour)")
            fig_q = go.Figure()
            fig_q.add_trace(go.Scatter(x=df["Date"], y=df[col_q], name=f"Charge {param_choix} (kg/j)", line=dict(color="#2c3e50"), fill='tozeroy', opacity=0.35))
            fig_q.update_layout(height=310, title=f"Charge quotidienne entrante à l'usine — {param_choix} (kg/j)", margin=dict(l=20, r=20, t=40, b=20))
            st.plotly_chart(fig_q, use_container_width=True)
            
            st.divider()
            st.markdown("#### 📊 Répartition annuelle moyenne des apports de masse par secteur")
            c_tbl, c_bar = st.columns([1.3, 1.7])
            with c_tbl:
                fmt_dict = {f"{c} (kg/an)": "{:,.1f}" for c in conts}
                st.dataframe(df_zc.style.format(fmt_dict), use_container_width=True, hide_index=True)
            with c_bar:
                fig_pie = go.Figure(go.Pie(labels=df_zc["Secteur"], values=df_zc[f"{param_choix} (kg/an)"], hole=0.4))
                fig_pie.update_layout(height=300, title=f"Part de chaque secteur — {param_choix}", margin=dict(l=10, r=10, t=40, b=10))
                st.plotly_chart(fig_pie, use_container_width=True)
        else:
            st.warning("Veuillez d'abord lancer la simulation dans l'onglet **2. Simulation Eau**.")

    # --- D. STRESS TEST (MONTE CARLO) ---
    with subtab_stress:
        st.markdown("#### 🎲 Analyse de Risque (Monte Carlo)")
        col_mc1, col_mc2 = st.columns(2)
        n_sims = col_mc1.slider("Nombre de simulations", 20, 200, 50, step=10)
        mc_years = col_mc2.slider("Horizon Stress Test (ans)", 5, 30, min(horizon_annees, 15))
        
        if st.button("Lancer Stress Test", type="primary"):
            progress_bar = st.progress(0)
            sims_vols = []
            cpt_fail = 0
            for n in range(n_sims):
                df_mc, db_mc, _ = run_simulation(
                    years=mc_years,
                    df_zones=edited_zones,
                    df_cap=edited_cap,
                    contaminants_list=contaminants_actifs,
                    start_year=annee_depart
                )
                sims_vols.append(df_mc["Volume"].values)
                if db_mc > 0: cpt_fail += 1
                progress_bar.progress((n+1)/n_sims)
            
            matrix = np.array(sims_vols)
            p95_curve = np.percentile(matrix, 95, axis=0)
            p50_curve = np.percentile(matrix, 50, axis=0)
            p10_curve = np.percentile(matrix, 10, axis=0)
            dates_mc = pd.date_range(f"{annee_depart}-01-01", periods=len(p50_curve), freq="D")
            
            st.session_state['mc_results'] = {
                "max_vol_95": np.max(p95_curve),
                "prob_fail": (cpt_fail / n_sims) * 100,
                "dates": dates_mc, "p95": p95_curve, "p50": p50_curve, "p10": p10_curve,
                "n_sims": n_sims, "mc_years": mc_years
            }
            st.session_state['mc_done'] = True
            progress_bar.empty()

        if st.session_state['mc_done']:
            mc = st.session_state['mc_results']
            fig_mc = go.Figure()
            fig_mc.add_trace(go.Scatter(x=mc['dates'], y=mc['p95'], name='P95 (Risque élevé)', line=dict(color='rgba(220,53,69,0.7)', width=1)))
            fig_mc.add_trace(go.Scatter(x=mc['dates'], y=mc['p10'], name='P10', line=dict(color='rgba(52,152,219,0.3)', width=1), fill='tonexty', fillcolor='rgba(52,152,219,0.15)'))
            fig_mc.add_trace(go.Scatter(x=mc['dates'], y=mc['p50'], name='P50 (Médiane)', line=dict(color='#0d6efd', width=2)))
            fig_mc.add_hline(y=seuil_debordement, line_color="red", line_dash="dash", annotation_text="Seuil Débordement")
            fig_mc.update_layout(height=480, title=f"Enveloppe de Risque Monte Carlo ({mc['n_sims']} scénarios sur {mc['mc_years']} ans)", margin=dict(l=20, r=20, t=40, b=20))
            st.plotly_chart(fig_mc, use_container_width=True)
            
            col_risk1, col_risk2 = st.columns(2)
            col_risk1.error(f"Volume P95 Max: {mc['max_vol_95']:,.0f} m³")
            col_risk2.warning(f"Probabilité de débordement: {mc['prob_fail']:.1f}%")

    # --- E. RAPPORT FINAL (COMPACT) ---
    with subtab_report:
        res = st.session_state['main_results']
        if res:
            with st.container(border=True):
                c_logo, c_info = st.columns([3, 1])
                with c_logo:
                    st.markdown(f"### 📄 RAPPORT : {nom_projet}")
                with c_info:
                    st.caption(f"Date : {datetime.date.today().strftime('%d/%m/%Y')}")
                
                st.divider()
                st.markdown("**1. HYPOTHÈSES GLOBALES**")
                html_params = f"""
                <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 15px;">
                    <div class="report-box"><div class="report-label">Horizon</div><div class="report-value">{annee_depart} – {annee_depart + horizon_annees} <span class="report-unit">({horizon_annees} ans)</span></div></div>
                    <div class="report-box"><div class="report-label">Vol. Min Hiver</div><div class="report-value">{vol_min:,.0f} <span class="report-unit">m³</span></div></div>
                    <div class="report-box"><div class="report-label">Seuil Débordement</div><div class="report-value">{seuil_debordement:,.0f} <span class="report-unit">m³</span></div></div>
                    <div class="report-box"><div class="report-label">Zones / Contaminants</div><div class="report-value">{len(edited_zones)} zones | {len(res['contaminants'])} param.</div></div>
                    <div class="report-box"><div class="report-label">Fonte Neige</div><div class="report-value">{melt_rate} <span class="report-unit">mm/°C/j</span></div></div>
                    <div class="report-box"><div class="report-label">Période Traitement</div><div class="report-value">{debut_trait_nom} - {fin_trait_nom}</div></div>
                </div>
                """
                st.markdown(html_params, unsafe_allow_html=True)

                st.markdown("**2. RÉSULTATS HYDRAULIQUES**")
                color_db = "#dc3545" if res['jours_debord'] > 0 else "#198754"
                html_res = f"""
                <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 15px;">
                    <div class="report-box"><div class="report-label">Volume Max Atteint</div><div class="report-value">{res['vol_max']:,.0f} <span class="report-unit">m³</span></div></div>
                    <div class="report-box"><div class="report-label">Moyenne Traitée</div><div class="report-value">{res['vol_moy_an']:,.0f} <span class="report-unit">m³/an</span></div></div>
                    <div class="report-box" style="border-left: 5px solid {color_db}"><div class="report-label">Jours Débordement</div><div class="report-value" style="color: {color_db}">{res['jours_debord']} <span class="report-unit">jours</span></div></div>
                </div>
                """
                st.markdown(html_res, unsafe_allow_html=True)

                st.markdown("**3. RÉSULTATS QUALITÉ & CHARGES À L'USINE**")
                cards_html = ""
                for c in res['contaminants']:
                    info = res['kpi_cont'][c]
                    border_col = "#dc3545" if (info['seuil'] > 0 and info['max_mgL'] > info['seuil']) else "#198754"
                    cards_html += f"""<div class="report-box" style="border-left: 5px solid {border_col}"><div class="report-label">{c} (Seuil: {info['seuil']} mg/L)</div><div class="report-value">{info['max_mgL']:.2f} <span class="report-unit">mg/L max</span> | {info['charge_an']:,.1f} <span class="report-unit">kg/an</span></div></div>"""
                st.markdown(f"""<div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px;">{cards_html}</div>""", unsafe_allow_html=True)

                if st.session_state['mc_done']:
                    st.divider()
                    st.markdown("**4. STRESS TEST (RISQUE)**")
                    mc = st.session_state['mc_results']
                    color_risk = "#dc3545" if mc['prob_fail'] > 0 else "#198754"
                    html_mc = f"""
                    <div style="display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px;">
                        <div class="report-box"><div class="report-label">Volume Pire Cas (P95)</div><div class="report-value">{mc['max_vol_95']:,.0f} <span class="report-unit">m³</span></div></div>
                        <div class="report-box" style="border-left: 5px solid {color_risk}"><div class="report-label">Probabilité Échec</div><div class="report-value" style="color: {color_risk}">{mc['prob_fail']:.1f} <span class="report-unit">%</span></div></div>
                    </div>
                    """
                    st.markdown(html_mc, unsafe_allow_html=True)

                st.divider()
                is_safe = res['jours_debord'] == 0 and (not st.session_state['mc_done'] or st.session_state['mc_results']['prob_fail'] == 0)
                if is_safe:
                    st.success("✅ **CONCLUSION HYDRAULIQUE : CONFORME.** Le système est stable sur l'horizon simulé.")
                else:
                    st.error("⚠️ **CONCLUSION HYDRAULIQUE : NON-CONFORME.** Des risques de débordement ont été détectés.")

            st.info("🖨️ Allez dans l'onglet **'5. Rapport Final'** et faites **CTRL + P** pour imprimer.")
        else:
            st.warning("Veuillez lancer la simulation dans l'onglet 2 pour voir le rapport.")

with tab_idf:
    st.header("⛈️ Calculs Hydrauliques (IDF)")
    data_idf = {"2 ans": [104,76,54,42,35,22,2.5], "5 ans": [140,105,75,58,48,30,3.5], "10 ans": [165,124,88,68,56,36,4.2], "25 ans": [195,150,110,85,70,45,5.0], "100 ans": [235,180,130,100,85,55,6.5]}
    df_idf = pd.DataFrame(data_idf, index=[5, 10, 15, 30, 60, 120, 1440])
    
    with st.expander("Voir / Modifier Table IDF", expanded=True):
        edited_idf = st.data_editor(df_idf, use_container_width=True)

    c1, c2 = st.columns(2)
    choix_T = c1.selectbox("Période Retour", edited_idf.columns, index=2)
    choix_D = c2.selectbox("Durée Pointe (min)", [d for d in edited_idf.index if d!=1440], index=2)
    
    try:
        i_pointe = edited_idf.loc[choix_D, choix_T]
        i_24h = edited_idf.loc[1440, choix_T] if 1440 in edited_idf.index else 0
        st.info(f"Pointe ({choix_D}min): **{i_pointe} mm/h** | Volume (24h): **{i_24h} mm/h**")
    except: i_pointe, i_24h = 0,0

    st.subheader("Surfaces Drainées")
    df_bassins = pd.DataFrame([{"Desc": "Toiture", "Ha": 1.5, "C": 0.95}, {"Desc": "Parking", "Ha": 0.8, "C": 0.90}, {"Desc": "Pelouse", "Ha": 2.5, "C": 0.25}])
    edited_bassins = st.data_editor(df_bassins, num_rows="dynamic", use_container_width=True)

    if i_pointe > 0 and not edited_bassins.empty:
        res_idf = edited_bassins.copy()
        res_idf["Q_Pointe_m3s"] = (res_idf["Ha"] * res_idf["C"] * i_pointe) / 360
        res_idf["Vol_24h_m3"] = res_idf["Ha"] * res_idf["C"] * i_24h * 240
        
        st.dataframe(res_idf.style.format({"Ha": "{:.2f}", "C": "{:.2f}", "Q_Pointe_m3s": "{:.3f}", "Vol_24h_m3": "{:.0f}"}), use_container_width=True)
        
        k1, k2, k3 = st.columns(3)
        k1.metric("Surface Totale", f"{res_idf['Ha'].sum():.2f} ha")
        k2.metric("Débit Pointe Total", f"{res_idf['Q_Pointe_m3s'].sum():.3f} m³/s")
        k3.metric("Volume 24h", f"{res_idf['Vol_24h_m3'].sum():.0f} m³", delta_color="inverse")
  
