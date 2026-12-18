from datetime import datetime

from ai_engine.graph import compile_graph


def main():
    app_graph = compile_graph()
    thread_id = f"manual-{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}"
    print(f"Starting manual pipeline run ({thread_id})...")
    final_state = None
    
    for event in app_graph.stream({"run_stats": {}}, config={"configurable": {"thread_id": thread_id}}):
        for node_name, node_state in event.items():
            print(f" -> Finished node: {node_name}")
            final_state = node_state

    print("\nPipeline run complete.")
    if final_state:
        stats = final_state["run_stats"]
        print("Final run_stats:", stats)
        for task in ("summarize", "translate"):
            if failures := stats.get(f"{task}_failed"):
                print(f"::warning::{task} failed for {failures} items. Check provider access and quota.")
                if not stats.get(f"{task}d"):
                    raise RuntimeError(f"No successful {task} calls. Check provider logs.")


if __name__ == "__main__":
    main()
