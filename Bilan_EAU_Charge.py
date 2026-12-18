import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import datetime

# --- 1. CONFIGURATION DE LA PAGE ---
st.set_page_config(layout="wide", page_title="Bilan_EAU_Charge")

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
    font-size: 1.1rem;
    font-weight: bold;
    color: #212529;
}
.report-unit {
    font-size: 0.9rem;
    color: #495057;
    font-weight: normal;
}
</style>
""", unsafe_allow_html=True)

st.title("💧 Simulateur Bilan Hydrique V24")
st.caption("Version 24 : Multi-zones évolutives & Capacité de traitement dynamique")

# --- 3. INITIALISATION MÉMOIRE ---
if 'mc_done' not in st.session_state: st.session_state['mc_done'] = False
if 'mc_results' not in st.session_state: st.session_state['mc_results'] = {}
if 'main_results' not in st.session_state: st.session_state['main_results'] = None

# --- 4. BARRE LATÉRALE (PARAMÈTRES GLOBAUX) ---
with st.sidebar:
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

# --- 5. FONCTIONS UTILITAIRES D'ÉVOLUTION ---
def get_surface_zone_par_annee(row, annee):
    """Calcule la surface d'une zone (m²) pour une année donnée (évolution linéaire)."""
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
    """Retourne la capacité de traitement (m³/j) active pour une année donnée (par paliers)."""
    df_sorted = df_cap.sort_values("Année")
    actives = df_sorted[df_sorted["Année"] <= annee]
    if actives.empty:
        return 0.0
    return float(actives.iloc[-1]["Capacité (m³/j)"])

# --- 6. MOTEUR DE CALCUL MULTI-ZONES ---
def run_simulation(years, df_zones, df_cap, start_year=2026, seed=None):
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
    
    # Pré-calcul des surfaces effectives (Surface * C) et capacités par année unique (rapide)
    unique_years = np.unique(years_arr)
    surface_totale_par_an = {}
    surface_eff_par_an = {}
    cap_par_an = {}
    
    for y in unique_years:
        s_tot = 0.0
        s_eff = 0.0
        for _, row in df_zones.iterrows():
            s_m2 = get_surface_zone_par_annee(row, y)
            s_tot += s_m2
            s_eff += s_m2 * float(row["Coeff. C"])
        surface_totale_par_an[y] = s_tot
        surface_eff_par_an[y] = s_eff
        cap_par_an[y] = get_capacite_traitement_par_annee(df_cap, y)

    # Tableaux de sortie
    vol_eau = np.zeros(n_days)
    vol_traite = np.zeros(n_days)
    stock_neige = np.zeros(n_days)
    apports_bv = np.zeros(n_days)
    cap_active = np.zeros(n_days)
    surface_active_ha = np.zeros(n_days)
    
    current_vol = vol_min 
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
        perte = (evap_simulee_mm[i] / 1000.0) * surface_plan_eau + autres_pertes
        
        current_vol += (apport - perte)
        
        traitement = 0.0
        if debut_trait <= m <= fin_trait:
            surplus = max(0.0, current_vol - vol_min)
            traitement = min(cap_jour, surplus)
        
        current_vol -= traitement
        if current_vol < 0: current_vol = 0.0
        if current_vol > seuil_debordement: overflow_count += 1
            
        vol_eau[i] = current_vol
        vol_traite[i] = traitement
        apports_bv[i] = apport_ruiss
        cap_active[i] = cap_jour
        surface_active_ha[i] = s_tot / 10000.0
        
    df_out = pd.DataFrame({
        "Date": dates,
        "Année": years_arr,
        "Volume": vol_eau,
        "Traitement": vol_traite,
        "Neige": stock_neige,
        "Apport_BV": apports_bv,
        "Capacite_Active": cap_active,
        "Surface_Totale_ha": surface_active_ha
    })
    return df_out, overflow_count

# --- 7. INTERFACE PRINCIPALE ---
tab_bilan, tab_idf = st.tabs(["🌊 Bilan Hydrique Multi-Zones", "⛈️ Gestion des Crues (IDF)"])

with tab_bilan:
    subtab_config, subtab_sim, subtab_stress, subtab_report = st.tabs([
        "1. Zones & Évolution",
        "2. Simulation",
        "3. Stress Test (Monte Carlo)",
        "4. Rapport Final"
    ])
    
    # --- A. CONFIGURATION DES ZONES ET CAPACITÉS ---
    with subtab_config:
        st.markdown("#### 🗺️ Définition des Zones du Bassin Versant")
        st.caption("Définissez chaque zone du site et son évolution dans le temps (interpolation linéaire entre l'année de début et l'année de fin). Cette structure servira ensuite aux bilans de masse (MES, NH₃-N, métaux).")
        
        default_zones = pd.DataFrame([
            {"Zone": "Fosse principale", "Année Début": annee_depart, "Année Fin": annee_depart + 10, "Surface Début (ha)": 25.0, "Surface Fin (ha)": 65.0, "Coeff. C": 0.90},
            {"Zone": "Halde à stériles", "Année Début": annee_depart, "Année Fin": annee_depart + 12, "Surface Début (ha)": 15.0, "Surface Fin (ha)": 55.0, "Coeff. C": 0.70},
            {"Zone": "Aire de minerai / Usine", "Année Début": annee_depart, "Année Fin": annee_depart + 1, "Surface Début (ha)": 12.0, "Surface Fin (ha)": 12.0, "Coeff. C": 0.85},
            {"Zone": "Secteur naturel / Non touché", "Année Début": annee_depart, "Année Fin": annee_depart + 15, "Surface Début (ha)": 118.0, "Surface Fin (ha)": 38.0, "Coeff. C": 0.35},
        ])
        
        edited_zones = st.data_editor(
            default_zones,
            num_rows="dynamic",
            use_container_width=True,
            key="editor_zones",
            column_config={
                "Coeff. C": st.column_config.NumberColumn(min_value=0.0, max_value=1.0, step=0.05, format="%.2f"),
                "Année Début": st.column_config.NumberColumn(step=1, format="%d"),
                "Année Fin": st.column_config.NumberColumn(step=1, format="%d"),
            }
        )
        
        st.divider()
        st.markdown("#### ⚙️ Évolution de la Capacité de Traitement (Paliers)")
        st.caption("Ajoutez les années où l'usine de traitement est agrandie ou modulée.")
        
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

        # Aperçu visuel immédiat de l'évolution du site
        annees_apercu = list(range(annee_depart, annee_depart + horizon_annees + 1))
        fig_evol = make_subplots(specs=[[{"secondary_y": True}]])
        
        for _, row in edited_zones.iterrows():
            surfs_ha = [get_surface_zone_par_annee(row, y) / 10000.0 for y in annees_apercu]
            fig_evol.add_trace(
                go.Bar(x=annees_apercu, y=surfs_ha, name=f"{row['Zone']} (ha)"),
                secondary_y=False
            )
        
        caps_apercu = [get_capacite_traitement_par_annee(edited_cap, y) for y in annees_apercu]
        fig_evol.add_trace(
            go.Scatter(x=annees_apercu, y=caps_apercu, name="Capacité traitement (m³/j)", mode="lines+markers", line=dict(color="black", width=3, shape="hv")),
            secondary_y=True
        )
        fig_evol.update_layout(
            barmode="stack",
            height=400,
            title="Aperçu de l'évolution des surfaces par zone & capacité de traitement",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
        )
        fig_evol.update_yaxes(title_text="Surface totale (ha)", secondary_y=False)
        fig_evol.update_yaxes(title_text="Capacité traitement (m³/j)", secondary_y=True)
        st.plotly_chart(fig_evol, use_container_width=True)

    # --- B. SIMULATION PRINCIPALE ---
    with subtab_sim:
        st.markdown(f"#### 🚀 Simulation Dynamique ({horizon_annees} ans)")
        if st.button("Lancer Simulation", type="primary"):
            with st.spinner('Calcul multi-zones en cours...'):
                df_res, jours_debord = run_simulation(
                    years=horizon_annees,
                    df_zones=edited_zones,
                    df_cap=edited_cap,
                    start_year=annee_depart
                )
                st.session_state['main_results'] = {
                    "vol_max": df_res["Volume"].max(),
                    "vol_moy_an": df_res["Traitement"].sum() / horizon_annees,
                    "jours_debord": jours_debord,
                    "surface_fin_ha": df_res["Surface_Totale_ha"].iloc[-1],
                    "cap_fin": df_res["Capacite_Active"].iloc[-1],
                    "df": df_res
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

    # --- C. STRESS TEST (MONTE CARLO) ---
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
                df_mc, db_mc = run_simulation(
                    years=mc_years,
                    df_zones=edited_zones,
                    df_cap=edited_cap,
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

    # --- D. RAPPORT FINAL (COMPACT) ---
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
                    <div class="report-box"><div class="report-label">Nb. Zones actives</div><div class="report-value">{len(edited_zones)} <span class="report-unit">zones</span></div></div>
                    <div class="report-box"><div class="report-label">Fonte Neige</div><div class="report-value">{melt_rate} <span class="report-unit">mm/°C/j</span></div></div>
                    <div class="report-box"><div class="report-label">Période Traitement</div><div class="report-value">{debut_trait_nom} - {fin_trait_nom}</div></div>
                </div>
                """
                st.markdown(html_params, unsafe_allow_html=True)

                st.markdown("**2. RÉSULTATS SIMULATION**")
                color_db = "#dc3545" if res['jours_debord'] > 0 else "#198754"
                html_res = f"""
                <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px;">
                    <div class="report-box"><div class="report-label">Volume Max Atteint</div><div class="report-value">{res['vol_max']:,.0f} <span class="report-unit">m³</span></div></div>
                    <div class="report-box"><div class="report-label">Moyenne Traitée</div><div class="report-value">{res['vol_moy_an']:,.0f} <span class="report-unit">m³/an</span></div></div>
                    <div class="report-box" style="border-left: 5px solid {color_db}"><div class="report-label">Jours Débordement</div><div class="report-value" style="color: {color_db}">{res['jours_debord']} <span class="report-unit">jours</span></div></div>
                </div>
                """
                st.markdown(html_res, unsafe_allow_html=True)

                if st.session_state['mc_done']:
                    st.divider()
                    st.markdown("**3. STRESS TEST (RISQUE)**")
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
                    st.success("✅ **CONCLUSION : CONFORME.** Le système est stable sur l'horizon simulé.")
                else:
                    st.error("⚠️ **CONCLUSION : NON-CONFORME.** Des risques de débordement ont été détectés.")

            st.info("🖨️ Allez dans l'onglet **'4. Rapport Final'** et faites **CTRL + P** pour imprimer.")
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
