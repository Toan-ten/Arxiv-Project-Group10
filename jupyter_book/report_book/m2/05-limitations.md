# Hạn chế và thảo luận

Kết quả cho thấy quy trình có thể thu được nội dung trên phần lớn phiên bản và tổ chức thành ba bảng dùng chung. Tuy nhiên, còn các hạn chế sau:

- **Độ đúng ngữ nghĩa:** Tỷ lệ trích xuất nội dung phản ánh việc thu được nội dung, không chứng minh mọi câu, công thức hoặc trích dẫn đều được phân tích đúng. Nhóm chưa có tập gán nhãn ngữ nghĩa để đo độ chính xác; kết quả phục hồi một phần vẫn khác kết quả strict.
- **LaTeX đa dạng:** Macro động, tệp gốc mơ hồ, môi trường chưa hỗ trợ và định dạng tài liệu tham khảo không đồng nhất có thể gây thiếu nội dung. Một số vùng nguồn chỉ được giữ trong tệp phụ. Kết quả không đạt cũng bao gồm trường hợp không có TeX hoặc không có nguồn, không chỉ lỗi parser.
- **Khử trùng lặp và phiên bản:** Chưa có số đếm trước deduplication để tính mức giảm. Số cạnh hierarchy không thay thế được số phần tử trước khử trùng lặp. Thống kê phiên bản chỉ phản ánh tập bản ghi đã thu thập, không bảo đảm arXiv không có phiên bản mới hơn.
- **Phép đo hiệu năng:** Tổng wall time là thời gian cộng dồn của các cohort, không phải thời gian cả nhóm chạy song song. RSS được lấy mẫu mỗi 100 ms trên cây tiến trình, có thể bỏ sót đỉnh ngắn hoặc tính lặp trang bộ nhớ dùng chung. Chưa có RSS trung bình, dung lượng đĩa cực đại và bằng chứng độc lập xác nhận Colab chỉ dùng CPU.

Hướng cải thiện là đánh giá thủ công một tập tài liệu đại diện, mở rộng các cấu trúc LaTeX còn thiếu và bổ sung bộ đếm trước/sau khử trùng lặp trong cùng phạm vi dữ liệu. Các kết quả chi tiết được giữ tại [trang thống kê](03-statistics.ipynb); nguồn và phương pháp đo nằm tại [trang dữ liệu](data-contract.md).
