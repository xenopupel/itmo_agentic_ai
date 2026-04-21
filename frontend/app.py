import json
import os
import requests
import streamlit as st

BACKEND = os.environ.get("BACKEND", "http://localhost:8000")

st.set_page_config(page_title="Steam Game Finder", layout="wide")
st.title("Steam Game Finder")
st.caption("Введи запрос на русском или английском — подберём живые игры из Steam")

query = st.text_input(
    "Что ищешь?",
    placeholder="атмосферный souls-like с коопом до 1000 рублей",
)

if st.button("Найти", type="primary") and query.strip():
    status_box = st.empty()
    cards_box = st.empty()

    status_box.info("Анализируем запрос...")

    # Всё собираем в памяти — рендерим один раз в конце
    games: dict[int, dict] = {}

    try:
        with requests.post(
            f"{BACKEND}/search",
            json={"query": query},
            stream=True,
            headers={"Accept": "text/event-stream"},
            timeout=45,
        ) as resp:
            current_event = None
            for raw in resp.iter_lines():
                if not raw:
                    current_event = None
                    continue
                line = raw.decode("utf-8") if isinstance(raw, bytes) else raw

                if line.startswith("event:"):
                    current_event = line[6:].strip()
                    continue
                if not line.startswith("data:"):
                    continue

                try:
                    data = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue

                if current_event == "ready_meta":
                    for g in data:
                        games[g["app_id"]] = g
                    status_box.info(f"Нашли {len(games)} кандидатов, проверяем релевантность...")

                elif current_event == "filter_decision":
                    for d in data:
                        if not d.get("passed"):
                            games.pop(d["app_id"], None)
                    status_box.info(f"Прошли фильтр: {len(games)} игр. Генерируем объяснения...")

                elif current_event == "explanation":
                    app_id = data["app_id"]
                    if app_id in games:
                        games[app_id]["explanation"] = data["text"]

                elif current_event == "done":
                    rejected = data.get("rejected")
                    if rejected:
                        status_box.warning(f"Запрос отклонён: {data.get('reject_reason', '')}")
                    elif not games:
                        status_box.warning("Ничего не нашли — попробуй переформулировать запрос.")
                    else:
                        status_box.success(f"Готово! Нашли {len(games)} игр.")
                        with cards_box.container():
                            cols = st.columns(2)
                            for i, g in enumerate(games.values()):
                                with cols[i % 2]:
                                    if g.get("header_image"):
                                        st.image(g["header_image"], use_container_width=True)
                                    st.subheader(g.get("name", ""))
                                    st.write(f"**{g.get('price') or 'N/A'}**")
                                    if g.get("explanation"):
                                        st.write(g["explanation"])
                                    st.markdown(f"[Открыть в Steam]({g.get('store_url', '')})")
                                    st.divider()
                    break

                elif current_event == "error":
                    status_box.error(f"Ошибка: {data.get('message', 'unknown')}")
                    break

    except requests.exceptions.ConnectionError:
        st.error("Не удалось подключиться к бэкенду. Запусти: make run-backend")
