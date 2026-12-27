const batteryPage = document.querySelector('#batterySensitivityPage');
const batteryNumber = value => Number(value).toLocaleString('en-US', {maximumFractionDigits: 1});

function batteryMetric(label, value) {
  const item = document.createElement('div');
  const title = document.createElement('span');
  const amount = document.createElement('b');
  item.className = 'pvgis-result-item';
  title.textContent = label;
  amount.textContent = value;
  item.append(title, amount);
  return item;
}

async function loadBatterySensitivity() {
  const updated = document.querySelector('#batterySensitivityUpdated');
  const base = document.querySelector('#batterySensitivityBase');
  const body = document.querySelector('#batterySensitivityRows');
  try {
    const response = await fetch('/api/battery-sensitivity', {cache: 'no-store'});
    const data = await response.json();
    if (!response.ok || data.error) throw Error(data.error || `Battery sensitivity request failed (${response.status})`);

    const stamp = new Intl.DateTimeFormat('en-GB', {
      timeZone: 'Africa/Johannesburg', dateStyle: 'medium', timeStyle: 'short'
    }).format(new Date(data.generated_at));
    updated.textContent = `${data.year} PVGIS year · generated ${stamp} · AC ${data.aircon_included ? 'included' : 'disabled'}`;

    base.replaceChildren(
      batteryMetric('Battery cases', String(data.cases.length)),
      batteryMetric('Annual AC profile', `${batteryNumber(data.aircon_kwh)} kWh`),
      batteryMetric('PV generation', `${batteryNumber(data.cases[0].annual_pv_kwh)} kWh`),
      batteryMetric('Projected load incl. AC', `${batteryNumber(data.cases[0].annual_load_kwh)} kWh`)
    );

    body.replaceChildren();
    for (const row of data.cases) {
      const tr = document.createElement('tr');
      const marginal = row.grid_saved_per_added_kwh == null
        ? 'Baseline'
        : `${batteryNumber(row.grid_saved_per_added_kwh)} kWh/kWh`;
      for (const value of [
        batteryNumber(row.battery_kwh),
        batteryNumber(row.annual_grid_kwh),
        batteryNumber(row.annual_grid_saved_kwh),
        marginal,
        batteryNumber(row.june_grid_kwh),
        batteryNumber(row.worst_14d_grid_kwh),
        batteryNumber(row.min_soc_kwh),
        batteryNumber(row.annual_curtailed_kwh)
      ]) {
        const td = document.createElement('td');
        td.textContent = value;
        tr.append(td);
      }
      body.append(tr);
    }
  } catch (error) {
    updated.textContent = error.message;
    base.replaceChildren();
    body.replaceChildren();
  }
}

document.querySelectorAll('.page-nav button').forEach(button => {
  button.addEventListener('click', () => {
    if (button.dataset.page === 'batterySensitivityPage') {
      document.querySelectorAll('#dashboardPage,#summaryPage,#solarAnalysisPage,#pvgisPage,#outagePage,#batterySensitivityPage')
        .forEach(page => { page.hidden = page.id !== 'batterySensitivityPage'; });
      loadBatterySensitivity();
    } else {
      batteryPage.hidden = true;
    }
  });
});
