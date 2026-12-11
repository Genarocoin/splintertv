// ============================================================
// Splinter TV - Favoritos, vistos y progreso (localStorage)
// ============================================================
const STORAGE_KEY = 'splinter_tv_data';

function getData() {
    try {
        const d = JSON.parse(localStorage.getItem(STORAGE_KEY));
        if (d && d.favoritos && d.vistos && d.progreso) return d;
    } catch (e) {}
    return { favoritos: {}, vistos: {}, progreso: {} };
}

function saveData(data) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
}

// ---------- FAVORITOS ----------
function toggleFavorito(animeId, title, poster) {
    const data = getData();
    if (data.favoritos[animeId]) {
        delete data.favoritos[animeId];
    } else {
        data.favoritos[animeId] = {
            title: title, poster: poster, addedAt: Date.now()
        };
    }
    saveData(data);
    actualizarUIFavoritos();
    return !!data.favoritos[animeId];
}

function esFavorito(animeId) {
    return !!getData().favoritos[animeId];
}

function getFavoritos() {
    return getData().favoritos;
}

// ---------- VISTOS ----------
function marcarVisto(animeId, epNumber) {
    const data = getData();
    if (!data.vistos[animeId]) data.vistos[animeId] = [];
    if (!data.vistos[animeId].includes(epNumber)) {
        data.vistos[animeId].push(epNumber);
        saveData(data);
    }
}

function esVisto(animeId, epNumber) {
    const data = getData();
    return (data.vistos[animeId] || []).includes(epNumber);
}

function getVistos(animeId) {
    return getData().vistos[animeId] || [];
}

// ---------- PROGRESO ----------
function guardarProgreso(animeId, epNumber, title, poster) {
    const data = getData();
    data.progreso[animeId] = {
        ep: epNumber, title: title, poster: poster,
        tiempo: 0, updatedAt: Date.now()
    };
    saveData(data);
}

function getProgreso() {
    return getData().progreso;
}

// ---------- UI GLOBAL ----------
function actualizarUIFavoritos() {
    const count = Object.keys(getData().favoritos).length;
    const badge = document.getElementById('favCount');
    if (badge) {
        badge.textContent = count > 0 ? count : '';
        badge.style.display = count > 0 ? 'inline' : 'none';
    }
    document.querySelectorAll('.fav-btn').forEach(btn => {
        const id = btn.dataset.animeId;
        if (esFavorito(id)) {
            btn.classList.add('active');
            btn.textContent = '❤️';
        } else {
            btn.classList.remove('active');
            btn.textContent = '🤍';
        }
    });
}

function renderizarFavoritos() {
    const container = document.getElementById('favoritosContainer');
    if (!container) return;
    const favoritos = getFavoritos();
    const ids = Object.keys(favoritos);
    if (ids.length === 0) {
        container.innerHTML = '<div class="alert alert-info">No tienes favoritos aún. Pulsa el ❤️ de cualquier anime.</div>';
        return;
    }
    let html = '<div class="row">';
    ids.forEach(id => {
        const f = favoritos[id];
        const t = (f.title || '').replace(/'/g, "\\'");
        html += `
        <div class="col-lg-2 col-md-3 col-sm-4 col-6 mb-4">
            <a href="/ver/${id}" class="anime-card">
                <button class="fav-btn active" data-anime-id="${id}"
                        onclick="event.preventDefault();event.stopPropagation();toggleFavorito('${id}','${t}','${f.poster}');renderizarFavoritos();">❤️</button>
                <img src="${f.poster}" alt="${f.title}" loading="lazy"
                     onerror="this.src='https://via.placeholder.com/200x280/2a2a4e/ffffff?text=Sin+Imagen'">
                <div class="card-body"><p class="title mb-0">${f.title}</p></div>
            </a>
        </div>`;
    });
    container.innerHTML = html + '</div>';
}

function renderizarContinuarViendo() {
    const container = document.getElementById('continuarContainer');
    if (!container) return;
    const progreso = getProgreso();
    const ids = Object.keys(progreso).sort((a, b) => progreso[b].updatedAt - progreso[a].updatedAt);
    if (ids.length === 0) {
        container.innerHTML = '<p class="text-muted">Aún no has visto ningún anime. Empieza desde el catálogo 📚</p>';
        return;
    }
    let html = '<div class="row">';
    ids.forEach(id => {
        const p = progreso[id];
        const nVistos = getVistos(id).length;
        html += `
        <div class="col-lg-2 col-md-3 col-sm-4 col-6 mb-4">
            <a href="/ver/${id}?ep=${p.ep}" class="anime-card">
                <div class="position-relative">
                    <img src="${p.poster}" alt="${p.title}" loading="lazy"
                         onerror="this.src='https://via.placeholder.com/200x280/2a2a4e/ffffff?text=Sin+Imagen'">
                    <span class="status-badge emitido">Continuar en Ep. ${p.ep}</span>
                </div>
                <div class="card-body">
                    <p class="title mb-0">${p.title}</p>
                    <small class="text-muted">${nVistos} episodios vistos</small>
                </div>
            </a>
        </div>`;
    });
    container.innerHTML = html + '</div>';
}

document.addEventListener('DOMContentLoaded', () => {
    actualizarUIFavoritos();
    if (document.getElementById('favoritosContainer')) renderizarFavoritos();
    if (document.getElementById('continuarContainer')) renderizarContinuarViendo();
});