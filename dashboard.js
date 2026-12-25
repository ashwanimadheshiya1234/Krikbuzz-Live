"use strict";

// ==========================================
// KRICKBUZZ LIVE - DASHBOARD
// ==========================================

const liveSockets = {};
const API_BASE = "";
let chatSocket = null;

function getTokenHeaders() {
    const token = localStorage.getItem("access_token");

    return token ? { "Authorization": "Bearer " + token } : {};
}

// ==========================================
// LOAD MATCHES
// ==========================================

async function loadMatches() {
    try {
        const response = await fetch(`${API_BASE}/api/matches`, {
            headers: getTokenHeaders()
        });

        if (!response.ok) {
            throw new Error("Matches API error: " + response.status);
        }

        const result = await response.json();

        const matches = Array.isArray(result) ?
            result :
            (result.matches || []);

        document.getElementById("totalMatches").textContent =
            matches.length;

        const liveMatches = matches.filter(match =>
            String(match.status || "").toLowerCase() === "live"
        );

        document.getElementById("liveMatches").textContent =
            liveMatches.length;

        displayMatches(liveMatches);

        for (const match of liveMatches) {
            await loadPreviousScore(match.id);
            connectLiveScore(match.id);
        }

    } catch (error) {
        console.error("Dashboard error:", error);
    }
}

// ==========================================
// DISPLAY MATCHES
// ==========================================

function displayMatches(matches) {
    const container = document.querySelector(".empty");

    if (!container) return;

    if (matches.length === 0) {
        container.innerHTML = `
            <h3>No Live Match Data Available</h3>
            <p>Live matches will appear here.</p>
        `;
        return;
    }

    container.innerHTML = matches.map(match => `
        <div class="match-card"
             style="margin-bottom:20px;text-align:left;padding:20px;">

            <h3>
                ${escapeHTML(match.team1 || "Team 1")}
                vs
                ${escapeHTML(match.team2 || "Team 2")}
            </h3>

            <p style="margin-top:10px;">
                Status: ${escapeHTML(match.status || "Live")}
            </p>

            <h2 id="score-${match.id}"
                style="color:#ffad00;margin-top:15px;">
                Loading Score...
            </h2>

            <p id="over-${match.id}">
                Loading overs...
            </p>

            <p id="latest-${match.id}" style="margin-top:8px;">
                Waiting for live updates...
            </p>
        </div>
    `).join("");
}

// ==========================================
// LOAD PREVIOUS BALLS
// ==========================================

async function loadPreviousScore(matchId) {
    try {
        const response = await fetch(
            `${API_BASE}/api/matches/${matchId}/balls?since=0`, { headers: getTokenHeaders() }
        );

        if (!response.ok) {
            throw new Error("Replay API error: " + response.status);
        }

        const result = await response.json();
        const balls = result.balls || [];

        const totalRuns = balls.reduce(
            (sum, ball) => sum + Number(ball.runs || 0),
            0
        );

        const totalWickets = balls.filter(
            ball => ball.wicket === true
        ).length;

        const lastBall = balls.length ?
            balls[balls.length - 1] :
            null;

        updateScore(matchId, totalRuns, totalWickets);

        if (lastBall) {
            updateOver(
                matchId,
                lastBall.over_number,
                lastBall.ball_number
            );
        } else {
            updateOver(matchId, 0, 0);
        }

    } catch (error) {
        console.error("Previous score error:", error);
    }
}

// ==========================================
// UPDATE SCORE
// ==========================================

function updateScore(matchId, runs, wickets) {
    const element = document.getElementById(`score-${matchId}`);

    if (element) {
        element.textContent = `${runs}/${wickets}`;
    }
}

function updateOver(matchId, over, ball) {
    const element = document.getElementById(`over-${matchId}`);

    if (element) {
        element.textContent = `Over: ${over}.${ball}`;
    }
}

// ==========================================
// LIVE SCORE WEBSOCKET
// ==========================================

function connectLiveScore(matchId) {
    if (liveSockets[matchId]) return;

    const protocol =
        window.location.protocol === "https:" ? "wss:" : "ws:";

    const socket = new WebSocket(
        `${protocol}//${window.location.host}/ws/live/${matchId}`
    );

    liveSockets[matchId] = socket;

    socket.onopen = function() {
        console.log("Live score connected:", matchId);
    };

    socket.onmessage = function(event) {
        try {
            const data = JSON.parse(event.data);

            if (data.type !== "LIVE_SCORE_UPDATE") return;
            if (Number(data.match_id) !== Number(matchId)) return;

            const scoreElement =
                document.getElementById(`score-${matchId}`);

            const latestElement =
                document.getElementById(`latest-${matchId}`);

            if (scoreElement) {
                const current = scoreElement.textContent.match(/^(\d+)\/(\d+)$/);

                let runs = current ? Number(current[1]) : 0;
                let wickets = current ? Number(current[2]) : 0;

                runs += Number(data.runs || 0);

                if (data.wicket) {
                    wickets += 1;
                }

                updateScore(matchId, runs, wickets);
            }

            updateOver(matchId, data.over, data.ball);

            if (latestElement) {
                latestElement.textContent =
                    `Latest Ball: ${data.runs} Runs` +
                    (data.wicket ? " | WICKET!" : "");
            }

        } catch (error) {
            console.error("Live update error:", error);
        }
    };

    socket.onerror = function(error) {
        console.error("WebSocket error:", error);
    };

    socket.onclose = function() {
        delete liveSockets[matchId];
        console.log("Live score disconnected:", matchId);
    };
}

// ==========================================
// LIVE CHAT
// ==========================================

function connectChat() {
    const messages = document.getElementById("chatMessages");
    const status = document.getElementById("chatStatus");

    if (!messages || !status) return;

    const protocol =
        window.location.protocol === "https:" ? "wss:" : "ws:";

    chatSocket = new WebSocket(
        `${protocol}//${window.location.host}/ws/chat`
    );

    chatSocket.onopen = function() {
        status.textContent = "Connected to Live Chat";
    };

    chatSocket.onmessage = function(event) {
        try {
            const data = JSON.parse(event.data);

            const message = document.createElement("p");
            message.style.padding = "8px";
            message.style.color = "white";

            const username = document.createElement("strong");
            username.textContent = (data.username || "User") + ": ";

            const content = document.createElement("span");
            content.textContent = data.message || "";

            message.appendChild(username);
            message.appendChild(content);

            messages.appendChild(message);
            messages.scrollTop = messages.scrollHeight;

        } catch (error) {
            console.error("Chat message error:", error);
        }
    };

    chatSocket.onerror = function() {
        status.textContent = "Chat connection error.";
    };

    chatSocket.onclose = function() {
        status.textContent = "Chat disconnected. Refresh to reconnect.";
    };
}

// ==========================================
// CHAT FORM
// ==========================================

function setupChatForm() {
    const form = document.getElementById("chatForm");
    const input = document.getElementById("chatInput");

    if (!form || !input) return;

    form.addEventListener("submit", function(event) {
        event.preventDefault();

        const message = input.value.trim();

        if (!message) return;

        if (!chatSocket || chatSocket.readyState !== WebSocket.OPEN) {
            document.getElementById("chatStatus").textContent =
                "Chat is not connected.";
            return;
        }

        chatSocket.send(message);
        input.value = "";
    });
}

// ==========================================
// HTML ESCAPE
// ==========================================

function escapeHTML(value) {
    return String(value).replace(/[&<>"']/g, character => {
        const entities = {
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#039;"
        };

        return entities[character];
    });
}

// ==========================================
// CLEANUP
// ==========================================

window.addEventListener("beforeunload", function() {
    Object.values(liveSockets).forEach(socket => socket.close());

    if (chatSocket) {
        chatSocket.close();
    }
});
// ==========================================
// AI PREDICTIONS
// ==========================================

async function loadPredictionMatches() {

    try {
        const response = await fetch("/api/matches", {
            headers: getTokenHeaders()
        });

        if (!response.ok) {
            throw new Error("Unable to load matches");
        }

        const result = await response.json();
        const matches = Array.isArray(result) ? result : (result.matches || []);

        const select = document.getElementById("predictionMatch");

        if (!select) return;

        select.innerHTML = '<option value="">Select Match</option>';

        matches.forEach(match => {
            const option = document.createElement("option");

            option.value = match.id;
            option.textContent =
                `${match.team1 || "Team 1"} vs ${match.team2 || "Team 2"} (ID: ${match.id})`;

            select.appendChild(option);
        });

    } catch (error) {
        console.error("Prediction matches error:", error);
    }
}

async function submitPrediction() {

    const matchId = document.getElementById("predictionMatch").value;
    const winner = document.getElementById("predictedWinner").value.trim();
    const confidence = Number(document.getElementById("predictionConfidence").value);

    const message = document.getElementById("predictionMessage");

    if (!matchId || !winner) {
        message.textContent = "Please select a match and enter predicted winner.";
        return;
    }

    if (!Number.isFinite(confidence) || confidence < 0 || confidence > 1) {
        message.textContent = "Confidence must be between 0 and 1.";
        return;
    }

    try {

        const response = await fetch("/api/predictions", {
            method: "POST",
            headers: {
                ...getTokenHeaders(),
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                match_id: Number(matchId),
                predicted_winner: winner,
                confidence: confidence
            })
        });

        const result = await response.json();

        if (!response.ok) {
            throw new Error(result.detail || "Prediction failed");
        }

        message.textContent = "Prediction saved successfully!";
        message.style.color = "#22c55e";

        loadPredictionHistory(matchId);

    } catch (error) {
        message.textContent = error.message;
        message.style.color = "#ff6464";
    }
}

async function loadPredictionHistory(matchId) {

    const container = document.getElementById("predictionResults");

    try {

        const response = await fetch(
            `/api/predictions/${matchId}`, { headers: getTokenHeaders() }
        );

        const predictions = await response.json();

        if (!response.ok) {
            throw new Error(predictions.detail || "Unable to load predictions");
        }

        if (!Array.isArray(predictions) || predictions.length === 0) {
            container.textContent = "No predictions available.";
            return;
        }

        container.innerHTML = predictions.map(item => `
            <div style="background:#081525;padding:15px;margin-bottom:10px;border-radius:8px;">
                <h3 style="color:#ffad00;">
                    ${escapeHTML(item.predicted_winner)}
                </h3>
                <p>Confidence: ${Number(item.confidence) * 100}%</p>
            </div>
        `).join("");

    } catch (error) {
        container.textContent = error.message;
    }
}

document.addEventListener("DOMContentLoaded", function() {

    loadPredictionMatches();

    const select = document.getElementById("predictionMatch");

    if (select) {
        select.addEventListener("change", function() {
            if (this.value) {
                loadPredictionHistory(this.value);
            }
        });
    }

});

// ==========================================
// INITIALIZE DASHBOARD
// ==========================================

document.addEventListener("DOMContentLoaded", function() {
    loadMatches();
    connectChat();
    setupChatForm();
}); // ==========================================
// AI PREDICTION - LOAD MATCHES
// ==========================================

async function loadPredictionMatches() {
    const select = document.getElementById("predictionMatch");

    if (!select) return;

    try {
        const response = await fetch("/api/matches", {
            headers: getTokenHeaders()
        });

        if (!response.ok) {
            throw new Error("Unable to load matches");
        }

        const result = await response.json();

        const matches = Array.isArray(result) ?
            result :
            (result.matches || []);

        select.innerHTML = '<option value="">Select Match ID</option>';

        matches.forEach(match => {
            const option = document.createElement("option");

            option.value = match.id;
            option.textContent =
                `Match ${match.id}: ${match.team1} vs ${match.team2}`;

            select.appendChild(option);
        });

    } catch (error) {
        console.error("Prediction matches error:", error);
    }
}

// ==========================================
// CREATE AI PREDICTION
// ==========================================

async function submitPrediction() {
    const matchId = document.getElementById("predictionMatch").value;
    const winner = document.getElementById("predictedWinner").value.trim();
    const confidence = Number(
        document.getElementById("predictionConfidence").value
    );

    const message = document.getElementById("predictionMessage");

    if (!matchId || !winner || confidence < 0 || confidence > 1) {
        message.textContent = "Please enter valid prediction details.";
        return;
    }

    try {
        const response = await fetch("/api/predictions", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                ...getTokenHeaders()
            },
            body: JSON.stringify({
                match_id: Number(matchId),
                predicted_winner: winner,
                confidence: confidence
            })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || "Prediction failed");
        }

        message.textContent = "Prediction created successfully!";

        loadPredictionHistory(matchId);

    } catch (error) {
        message.textContent = error.message;
        console.error(error);
    }
}

// ==========================================
// PREDICTION HISTORY
// ==========================================

async function loadPredictionHistory(matchId) {
    const results = document.getElementById("predictionResults");

    if (!results) return;

    try {
        const response = await fetch(
            `/api/predictions/${matchId}`, { headers: getTokenHeaders() }
        );

        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.detail || "History loading failed");
        }

        results.innerHTML = "";

        if (!data.length) {
            results.textContent = "No predictions found.";
            return;
        }

        data.forEach(item => {
            const div = document.createElement("div");
            div.style.padding = "10px";
            div.style.marginBottom = "8px";

            div.textContent =
                `Winner: ${item.predicted_winner} | Confidence: ${item.confidence}`;

            results.appendChild(div);
        });

    } catch (error) {
        results.textContent = error.message;
        console.error(error);
    }
}

// ==========================================
// INITIALIZE PREDICTIONS
// ==========================================

document.addEventListener("DOMContentLoaded", function() {
    loadPredictionMatches();

    const matchSelect = document.getElementById("predictionMatch");

    if (matchSelect) {
        matchSelect.addEventListener("change", function() {
            if (this.value) {
                loadPredictionHistory(this.value);
            }
        });
    }
});