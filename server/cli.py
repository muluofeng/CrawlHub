"""命令行工具：python -m server.cli create-node <名称>  （打印节点令牌，便于脚本化部署）"""
import sys

from server.api.admin import create_node
from server.db import SessionLocal, init_db


def main():
    if len(sys.argv) < 3 or sys.argv[1] != "create-node":
        print("用法：python -m server.cli create-node <节点名>")
        sys.exit(1)
    init_db()
    with SessionLocal() as db:
        node, token = create_node(db, sys.argv[2])
    print(f"节点 {node.name} (id={node.id}) 令牌：{token}")


if __name__ == "__main__":
    main()
