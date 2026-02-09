import os
import sys
import shutil
from multiprocessing import Pool, cpu_count, freeze_support
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, 
    QLineEdit, QPushButton, QFileDialog, QTreeWidget, QTreeWidgetItem, 
    QProgressBar, QLabel, QSpinBox, QMessageBox, QHeaderView, QComboBox
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QSize
from PyQt6.QtGui import QFont

# --- 核心计算逻辑 ---

def get_recursive_info(path, current_depth, max_depth):
    """
    递归扫描函数：返回当前目录下所有项的大小
    如果当前深度 < 最大深度，则会继续深入
    """
    results = {}
    try:
        total_size = 0
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_file(follow_symlinks=False):
                        f_size = entry.stat().st_size
                        total_size += f_size
                        # 文件总是记录
                        results[entry.path] = (f_size, False)
                    elif entry.is_dir(follow_symlinks=False):
                        # 如果是文件夹，计算其总大小
                        d_size = get_dir_size_limitless(entry.path)
                        total_size += d_size
                        results[entry.path] = (d_size, True)
                        
                        # 核心逻辑：如果还没达到预扫描深度，则继续向下挖掘
                        if current_depth < max_depth:
                            sub_results = get_recursive_info(entry.path, current_depth + 1, max_depth)
                            results.update(sub_results)
                except Exception:
                    continue
        return results
    except Exception:
        return {}

def get_dir_size_limitless(path):
    """最快速度计算文件夹总大小（递归）"""
    total = 0
    try:
        with os.scandir(path) as it:
            for entry in it:
                if entry.is_file(follow_symlinks=False):
                    total += entry.stat().st_size
                elif entry.is_dir(follow_symlinks=False):
                    total += get_dir_size_limitless(entry.path)
    except Exception:
        pass
    return total

def scan_wrapper(args):
    """多进程包装器"""
    path, max_depth = args
    # 初始调用深度为1
    return get_recursive_info(path, 1, max_depth)

def delete_task(path):
    """多进程删除"""
    try:
        if os.path.isdir(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
        return path, True
    except Exception:
        return path, False

def format_size(bytes):
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if bytes < 1024:
            return f"{bytes:.2f} {unit}"
        bytes /= 1024
    return f"{bytes:.2f} PB"

# --- 线程类 ---

class ScanWorker(QThread):
    progress = pyqtSignal(int)
    finished = pyqtSignal(dict) # 返回所有路径及其对应的大小信息

    def __init__(self, root_path, process_count, mode_index):
        super().__init__()
        self.root_path = root_path
        self.process_count = process_count
        # mode_index: 0=1层, 1=3层, 2=全量
        self.max_depth = [1, 3, 999][mode_index]

    def run(self):
        try:
            entries = [os.path.join(self.root_path, f) for f in os.listdir(self.root_path)]
        except Exception:
            self.finished.emit({})
            return

        if not entries:
            self.finished.emit({})
            return

        final_data = {}
        total = len(entries)
        
        # 将一级子项分发给多进程，每个进程负责一个子项及其向下挖掘的任务
        task_args = [(p, self.max_depth) for p in entries]
        
        with Pool(processes=self.process_count) as pool:
            for i, res_dict in enumerate(pool.imap_unordered(scan_wrapper, task_args)):
                final_data.update(res_dict)
                self.progress.emit(int((i + 1) / total * 100))
        
        self.finished.emit(final_data)

class DeleteWorker(QThread):
    progress = pyqtSignal(int)
    item_deleted = pyqtSignal(str, bool)
    all_finished = pyqtSignal()

    def __init__(self, path_list, process_count):
        super().__init__()
        self.path_list = path_list
        self.process_count = process_count

    def run(self):
        total = len(self.path_list)
        if total == 0:
            self.all_finished.emit()
            return
        with Pool(processes=self.process_count) as pool:
            for i, (path, success) in enumerate(pool.imap_unordered(delete_task, self.path_list)):
                self.item_deleted.emit(path, success)
                self.progress.emit(int((i + 1) / total * 100))
        self.all_finished.emit()

# --- 主界面 ---

class ParallelPurgeUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.size_cache = {} # 存储所有预扫描过的路径大小
        self.init_ui()

    def init_ui(self):
        self.setWindowTitle("ParallelPurge - 高性能磁盘空间清理工具")
        self.resize(1100, 800)
        
        # 全局字体设置
        font = QFont("Microsoft YaHei", 11)
        self.setFont(font)

        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        layout = QVBoxLayout(main_widget)
        layout.setSpacing(15)

        # 顶部布局
        top_layout = QHBoxLayout()
        
        self.path_input = QLineEdit()
        self.path_input.setPlaceholderText("选择或输入扫描路径...")
        self.path_input.setFixedHeight(35)
        
        btn_browse = QPushButton("浏览")
        btn_browse.setFixedSize(80, 35)
        btn_browse.clicked.connect(self.browse_folder)

        # 模式选择
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["快速模式 (仅1层)", "深度模式 (前3层)", "全量模式 (所有层级)"])
        self.mode_combo.setFixedHeight(35)
        self.mode_combo.setFixedWidth(180)

        label_proc = QLabel("进程数:")
        self.spin_proc = QSpinBox()
        self.spin_proc.setRange(1, 128)
        self.spin_proc.setValue(8)
        self.spin_proc.setFixedSize(60, 35)

        self.btn_scan = QPushButton("开始扫描")
        self.btn_scan.setFixedSize(120, 35)
        self.btn_scan.setStyleSheet("background-color: #2E7D32; color: white; font-weight: bold; border-radius: 4px;")
        self.btn_scan.clicked.connect(self.start_scan)

        top_layout.addWidget(QLabel("路径:"))
        top_layout.addWidget(self.path_input)
        top_layout.addWidget(btn_browse)
        top_layout.addWidget(QLabel("扫描深度:"))
        top_layout.addWidget(self.mode_combo)
        top_layout.addWidget(label_proc)
        top_layout.addWidget(self.spin_proc)
        top_layout.addWidget(self.btn_scan)
        layout.addLayout(top_layout)

        # 文件树展示
        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["名称", "占用大小", "路径"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.tree.setColumnWidth(1, 150)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        
        # 优化视觉：增大行高和字体
        self.tree.setStyleSheet("""
            QTreeWidget::item { 
                height: 38px; 
                border-bottom: 1px solid #EEE;
            }
            QTreeWidget::item:selected {
                background-color: #E3F2FD;
                color: #1565C0;
            }
        """)
        self.tree.setFont(QFont("Microsoft YaHei", 10))
        
        layout.addWidget(self.tree)

        # 底部栏
        bottom_layout = QHBoxLayout()
        self.scan_pbar = QProgressBar()
        self.scan_pbar.setFormat("扫描进度: %p%")
        self.scan_pbar.setFixedHeight(25)
        
        self.del_pbar = QProgressBar()
        self.del_pbar.setFormat("删除进度: %p%")
        self.del_pbar.setFixedHeight(25)
        self.del_pbar.setStyleSheet("QProgressBar::chunk { background-color: #C62828; }")

        self.btn_add_delete = QPushButton("添加并执行删除")
        self.btn_add_delete.setFixedSize(180, 40)
        self.btn_add_delete.setStyleSheet("background-color: #EF6C00; color: white; font-weight: bold; border-radius: 4px;")
        self.btn_add_delete.clicked.connect(self.add_to_delete_queue)

        bottom_layout.addWidget(self.scan_pbar)
        bottom_layout.addWidget(self.del_pbar)
        bottom_layout.addWidget(self.btn_add_delete)
        layout.addLayout(bottom_layout)

        self.statusBar().showMessage("准备就绪")

    def browse_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择文件夹")
        if path:
            self.path_input.setText(path)

    def start_scan(self):
        root_path = self.path_input.text().strip()
        if not os.path.exists(root_path):
            QMessageBox.warning(self, "错误", "目标路径不存在！")
            return

        self.tree.clear()
        self.size_cache = {}
        self.btn_scan.setEnabled(False)
        self.statusBar().showMessage(f"正在进行多进程预扫描...")
        
        self.scan_worker = ScanWorker(root_path, self.spin_proc.value(), self.mode_combo.currentIndex())
        self.scan_worker.progress.connect(self.scan_pbar.setValue)
        self.scan_worker.finished.connect(self.on_scan_finished)
        self.scan_worker.start()

    def on_scan_finished(self, results):
        self.btn_scan.setEnabled(True)
        self.size_cache = results
        self.statusBar().showMessage(f"扫描完成，已加载预计算数据")
        
        root_path = self.path_input.text().strip()
        # 加载第一层
        self.populate_tree(root_path, self.tree.invisibleRootItem())
        self.tree.itemExpanded.connect(self.on_item_expanded)

    def populate_tree(self, parent_path, parent_item):
        """通用填充逻辑：基于缓存快速填充"""
        try:
            sub_items = []
            # 遍历当前路径下的直接子项
            for name in os.listdir(parent_path):
                full_path = os.path.join(parent_path, name)
                if full_path in self.size_cache:
                    size, is_dir = self.size_cache[full_path]
                else:
                    # 如果缓存没有（模式外），实时计算
                    if os.path.isdir(full_path):
                        size = get_dir_size_limitless(full_path)
                        is_dir = True
                    else:
                        size = os.path.getsize(full_path)
                        is_dir = False
                
                sub_items.append((name, size, full_path, is_dir))

            # 排序：大的在前
            sub_items.sort(key=lambda x: x[1], reverse=True)

            for n, s, p, is_d in sub_items:
                child = QTreeWidgetItem(parent_item)
                child.setText(0, n + ("/" if is_d else ""))
                child.setText(1, format_size(s))
                child.setText(2, p)
                if is_d:
                    child.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        except Exception as e:
            print(f"Error populating {parent_path}: {e}")

    def on_item_expanded(self, item):
        """展开时：如果子项已经预计算，直接加载，否则实时扫描"""
        if item.childCount() > 0:
            return
        path = item.text(2)
        self.populate_tree(path, item)

    def add_to_delete_queue(self):
        selected_items = self.tree.selectedItems()
        if not selected_items:
            return
        paths = [i.text(2) for i in selected_items]
        msg = f"确定删除选中的 {len(paths)} 个项目？\n\n警告：删除后无法在回收站找回！"
        if QMessageBox.question(self, "确认删除", msg) == QMessageBox.StandardButton.Yes:
            self.btn_add_delete.setEnabled(False)
            self.del_worker = DeleteWorker(paths, self.spin_proc.value())
            self.del_worker.progress.connect(self.del_pbar.setValue)
            self.del_worker.item_deleted.connect(self.on_item_deleted)
            self.del_worker.all_finished.connect(self.on_delete_finished)
            self.del_worker.start()

    def on_item_deleted(self, path, success):
        if success:
            items = self.tree.findItems(path, Qt.MatchFlag.MatchExactly, 2)
            for i in items:
                (i.parent() or self.tree.invisibleRootItem()).removeChild(i)

    def on_delete_finished(self):
        self.btn_add_delete.setEnabled(True)
        self.del_pbar.setValue(100)
        QMessageBox.information(self, "完成", "选定项目已成功清理")
        self.del_pbar.setValue(0)

if __name__ == "__main__":
    freeze_support()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    window = ParallelPurgeUI()
    window.show()
    sys.exit(app.exec())