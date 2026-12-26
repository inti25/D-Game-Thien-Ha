# Auto D-Game: Thiên Hạ

Ngôn ngữ miền cho công cụ tự động hóa quản lý thành trì, nghiên cứu khoa kỹ và thảo phạt trong trò chơi web **D-Game: Thiên Hạ**.

## Tài khoản & Xác thực

**Hồ sơ Tài khoản**:
Bản ghi định danh người chơi theo tên đăng nhập và máy chủ, đi kèm tùy chọn kết nối riêng để công cụ tách biệt cấu hình và lịch sử hoạt động giữa các nhân vật.
_Avoid_: Account object, cấu hình đăng nhập, acc

**Phiên Trình duyệt**:
Quá trình người chơi trực tiếp đăng nhập trên cửa sổ trình duyệt thật để công cụ tự động tiếp nhận cookie hợp lệ mà không can thiệp hay vượt qua bước kiểm tra người thật.
_Avoid_: Auto-login, bypass Turnstile, bot browser

**Kho Phiên cục bộ**:
Nơi lưu trữ tách biệt và được bảo vệ các cookie đã đăng nhập trên máy người dùng, giúp công cụ tự khôi phục phiên làm việc ở những lần mở sau và xóa sạch khi đăng xuất.
_Avoid_: File mật khẩu, token cache trong settings

**Gia hạn Phiên**:
Cơ chế tự động duy trì và cấp lại phiên làm việc hợp lệ (lưu cookie xoay vòng, kiểm tra hạn phiên định kỳ và vào lại máy chủ khi phiên gameplay bị ngắt) mà không can thiệp bước xác minh người thật.
_Avoid_: Auto-relogin, bypass session

**Hạn Phiên**:
Thời điểm hết hiệu lực của phiên đăng nhập hiện tại do máy chủ trò chơi cung cấp, làm căn cứ để hiển thị và chủ động **Gia hạn Phiên** trước khi gián đoạn.
_Avoid_: TTL, token timeout

**Phiên Quản Trị Web**:
Phiên đăng nhập bảo vệ quyền truy cập vào Bảng Điều Khiển Web, tách biệt hoàn toàn với phiên đăng nhập vào trò chơi của từng **Hồ sơ Tài khoản**.
_Avoid_: Admin token, web cookie, đăng nhập game

## Quản trị Thành trì

**Thành trì**:
Một đơn vị hành chính thuộc quyền kiểm soát của người chơi, gồm thành chính và các thành phụ, mỗi nơi sở hữu công trình, dân số, dân nộ và hàng đợi riêng.
_Avoid_: City ID, làng, map node

**Quy hoạch Công trình**:
Danh sách các công trình và cấp đích mong muốn cho từng **Thành trì** để công cụ tự động nâng cấp, xếp hàng đợi và tùy chọn tăng tốc.
_Avoid_: Build list, danh sách xây thô

**An dân**:
Các nghi thức giảm dân nộ tại **Thành trì** (*Phát chẩn*, *Cầu phúc*, *Tế thiên*) được kích hoạt khi dân nộ vượt ngưỡng an toàn.
_Avoid_: Buff dân, civic action

**Quy hoạch Khoa kỹ**:
Danh sách các khoa kỹ và cấp đích cần nghiên cứu tại Đại Học Điện, áp dụng cơ chế xếp hàng chờ tối đa theo năng lực của điện.
_Avoid_: Tech tree config, danh sách tech

**Cấp Hiện Tại**:
Cấp độ thực tế mới nhất của công trình hoặc khoa kỹ đọc trực tiếp từ máy chủ trò chơi (`Cấp HT`).
_Avoid_: Level cũ, raw level

**Cấp Mục Tiêu**:
Cấp độ mong muốn (từ 1 đến 35) mà người chơi đặt trong **Quy hoạch Công trình** hoặc **Quy hoạch Khoa kỹ** để công cụ tự động nâng cấp tới mức đó (`Cấp MT`).
_Avoid_: Level cap, max config

**Đồng bộ Bảo toàn**:
Cơ chế cập nhật **Cấp Hiện Tại** và công trình mới xây từ máy chủ vào hồ sơ mà không làm mất **Cấp Mục Tiêu**, trạng thái bật/tắt hay thứ tự ưu tiên người chơi đã thiết lập.
_Avoid_: Ghi đè danh sách, reset profile

## Chiến sự & Thảo phạt

**Chiến dịch Thảo phạt**:
Một tuyến ải PvE theo chương (*Sơn tặc*, *Đổng Trác*, *Quan Độ*) mà đội quân được cử đi đánh liên tục theo chế độ tiến ải, đánh lại ải đã qua hoặc cố định ải.
_Avoid_: Farm map, dungeon, mission ID

**Sĩ khí tối thiểu**:
Ngưỡng sĩ khí mục tiêu (từ 20 đến 100) mà toàn bộ **Đội quân** được chọn phải đạt để đủ chuẩn giao chiến trong **Chiến dịch Thảo phạt** hoặc **Bình Man**.
_Avoid_: min_morale, sàn sĩ khí, ngưỡng luyện

**Mục tiêu Luyện Sĩ khí**:
Gói mức sĩ khí đích tại Binh Trường (*1 lượt*, *60*, *80*, *100*) được chọn khi gửi lệnh huấn luyện sĩ khí cho đội quân.
_Avoid_: train_goal, mốc xuất quân

**Trận hình**:
Sơ đồ dàn quân có quan hệ khắc chế vòng tròn (*Trùy hình*, *Câu hình*, *Cơ hình*, *Hạc Dực*, *Ngư Lân*), hoặc chọn *Từng đội* theo mặc định của từng đạo quân.
_Avoid_: Đội hình thô, formation code

**Lệnh chiến thuật**:
Chỉ thị hành động áp dụng cho mỗi hiệp giao chiến (*Từng đội*, *Đánh thường*, *Mãnh kích*, *Cố thủ*, *Đơn đấu*).
_Avoid_: Skill, action code, tactic ID

**Mưu kế Mưu sĩ**:
Kế sách đặc biệt do mưu sĩ thi triển trong trận (*Đột kích*, *Mãnh công*, *Thủy công*, *Hỏa tiễn*, *Phản kế*) khi đủ điểm thể lực mưu sĩ.
_Avoid_: Buff tướng, spell, plan code

**Giám sát Chiến trường**:
Tác vụ theo dõi mọi trận đánh đang diễn ra theo từng hiệp để tự động phân bổ mục tiêu, điều chỉnh **Trận hình** khắc chế và gửi **Lệnh chiến thuật** hoặc **Mưu kế Mưu sĩ**.
_Avoid_: Auto battle, combat watcher

**Phân bổ Mục tiêu**:
Quy tắc gán từng đạo quân phe ta vào các đạo quân phe địch trong hiệp đấu (*Phân bổ đồng đều*, *Dồn địch ít quân nhất*, hoặc *Dồn địch đông quân nhất*).
_Avoid_: Focus fire config, target rule

**Ưu thế Trận hình**:
Mức tương khắc giữa **Trận hình** của đạo quân phe ta và đạo địch mục tiêu trên vòng khắc chế 5 chiều (*Khắc chế*, *Ưu thế*, *Hòa*, *Hơi yếu*, *Bị khắc*).
_Avoid_: Formation bonus, hệ số trận

**Lôi Đài**:
Giải đấu PvP loại trực tiếp 1v1 diễn ra 2 lần mỗi ngày (11:00 và 20:00, tối đa 32 Thành chủ, mỗi trận tối đa 10 hiệp), nơi người chơi đăng ký một cặp Võ tướng và Quan văn cùng **Biên chế Lôi Đài**.
_Avoid_: Arena, giải đấu, võ đài

**Biên chế Lôi Đài**:
Cấu hình phân bổ tối đa 10.000 quân cho 4 binh chủng, 3 ô **Quân giới** bậc 5 miễn phí theo từng binh chủng cùng **Trận hình**, **Lệnh chiến thuật** và **Mưu kế Mưu sĩ** mặc định dùng riêng trong **Lôi Đài**.
_Avoid_: Arena lineup, đội hình tạm

**Quân giới**:
Trang bị chiến đấu gắn cho từng binh chủng (gồm 5 bậc Giáp, 5 bậc Vũ khí, 5 bậc Chiến mã và *Lõi Công thành xa*), được chế tạo tại **Xưởng Quân giới** để cấp cho quân đội (riêng **Biên chế Lôi Đài** dùng bản bậc 5 miễn phí với 1 ô Chính đúng chủng loại và 2 ô Phụ tùy chọn).
_Avoid_: Gear, item, equipment

**Đội quân**:
Một đơn vị tác chiến biên chế tại Binh Trường của **Thành trì**, gồm Võ tướng chỉ huy, Mưu sĩ (tùy chọn), quân số theo 4 binh chủng và **Quân giới** trang bị từ kho thành.
_Avoid_: army, squad, đạo

**Thứ tự Xuất quân**:
Thứ tự sắp xếp tường minh các **Đội quân** đã chọn trong **Chiến dịch Thảo phạt** hoặc từng **Căn cứ** của **Bình Man**, quyết định đúng thứ tự danh sách đội gửi đi khi xuất quân.
_Avoid_: army_order, slot quân, ưu tiên đội thô

**Biên chế Quân đội**:
Cấu hình và thao tác lập mới, chỉnh sửa, trang bị **Quân giới**, chuyển quân hoặc giải thể **Đội quân** tại Binh Trường (tách biệt với **Biên chế Lôi Đài**).
_Avoid_: setup quân, build đội, lineup

**Định mức Biên chế**:
Quân số mục tiêu theo binh chủng trong cấu hình Thảo phạt làm căn cứ tự động bù quân, gồm hai chế độ: *Theo từng đội* (gắn riêng từng **Đội quân**) và **Biên chế Chung**.
_Avoid_: squad_targets, preset quân, template đội

**Biên chế Chung**:
Cấu hình quân số mục tiêu dùng chung theo 3 binh chủng (*Bộ binh*, *Kỵ binh*, *Cung thủ*) áp dụng cho toàn bộ các **Đội quân** được chọn trong Thảo phạt, tự co theo tỷ lệ khi vượt sức chứa Võ tướng và không cắt giảm quân thừa.
_Avoid_: shared_targets, khuôn quân chung, biên chế mẫu

**San đều Quân**:
Thao tác điều chuyển binh lính qua lại giữa các **Đội quân** nhàn rỗi cùng **Thành trì** (cùng bộ **Quân giới** trên binh chủng đó) để cân bằng quân số trước khi xuất kích.
_Avoid_: balance troops, auto split, chia lại quân

## Quân giới & Chế tạo

**Xưởng Quân giới**:
Ba nhóm công trình chuyên chế tạo **Quân giới** trong **Thành trì** (*Xưởng Khôi Giáp*, *Xưởng Vũ Khí*, *Xưởng Mã xa*), bao gồm cả xưởng chính và xưởng xây trên lô đất phụ ở thành cấp 3.
_Avoid_: Workshop, factory, lò rèn

**Quy hoạch Quân giới**:
Danh sách các loại **Quân giới** kèm định mức chế tạo theo từng **Thành trì** để công cụ tự động điều phối **Xưởng Quân giới** (đặt `0` để chế liên tục hoặc đặt mục tiêu tồn kho cụ thể).
_Avoid_: Craft list, queue đồ, auto rèn

**Dự trữ Tài nguyên**:
Ngưỡng tài nguyên tối thiểu giữ lại trong **Thành trì** mà tác vụ **Quy hoạch Quân giới** không được tiêu thụ nhằm tránh làm cạn tài nguyên của xây dựng, nghiên cứu và chiến sự.
_Avoid_: Buffer, floor tài nguyên

## Phúc lợi

**Phúc lợi**:
Nhóm quyền lợi miễn phí định kỳ cấp tài khoản mà công cụ tự động thu thập trong nền, gồm **Bổng lộc** hằng ngày, **Quà Online** theo thời lượng trực tuyến và lượt gieo **Hành trình Đèn Sao** trong thời gian sự kiện.
_Avoid_: Rewards, bonus, daily claim, nhận quà chung

**Bổng lộc**:
Khoản Vàng nhận một lần mỗi ngày theo Tước vị hiện tại của Thành chủ (làm mới lúc 00:00 giờ Việt Nam), chuyển thẳng vào ngân khố **Thành trì** chính.
_Avoid_: Stipend, lương ngày, tiền tước vị

**Quà Online**:
Chuỗi 7 mốc phần thưởng (1, 5, 10, 20, 30, 45, 60 phút) mở khóa dần theo thời lượng trực tuyến tích lũy trong ngày và cộng về **Thành trì** chính.
_Avoid_: Online gift, quà trực tuyến, mốc phút

**Hành trình Đèn Sao**:
Tuyến bàn cờ 36 ô trong sự kiện mùa hội (*Vạn Đăng Khai Xuân*), nơi người chơi dùng lượt gieo xúc xắc miễn phí (hồi 1 lượt mỗi giờ, tích tối đa 10 lượt) để nhận **Ấn Hoa Đăng** và rương thưởng sự kiện.
_Avoid_: dice, auto xúc xắc, bàn cờ sự kiện, monopoly

**Ấn Hoa Đăng**:
Tiền tệ sự kiện dùng chung toàn tài khoản, thu được từ **Hành trình Đèn Sao** và **Quân hội** để đổi phần thưởng tại Cửa hàng Hoa Đăng.
_Avoid_: seals, điểm event, xu lễ hội

## Bình Man & Sơn Hà Đồ

**Bình Man**:
Tác vụ tự động quét và xuất quân đánh **Trại Man** và **Quân hội** quanh nhiều **Căn cứ** song song, tách biệt khỏi **Chiến dịch Thảo phạt**.
_Avoid_: Farm Man, auto quái, đánh Man thủ công

**Trại Man**:
Mục tiêu dã ngoại thuộc 7 bộ tộc trên Sơn Hà Đồ (*Uy Quốc*, *Tiên Ti*, *Ô Hoàn*, *Sơn Việt*, *Khương Để*, *Nữ Chân*, *Hung Nô*) mà người chơi xuất quân tiêu diệt hoặc **Bắt sống** **Tướng Man tộc**.
_Avoid_: Bãi quái, mob, dungeon node, Man Thường

**Quân hội**:
Mục tiêu dã ngoại theo sự kiện trên Sơn Hà Đồ (*Tuyết Khấu*, *Hắc Phong Kỵ*) có hạn mức lượt thắng tích lũy theo ngày, không thuộc 7 bộ tộc **Trại Man** và không rơi **Phù hiệu Man tộc** hay **Tướng Man tộc**.
_Avoid_: Tuyết khẩu, Man sự kiện, boss hội, vd27

**Doanh trại**:
Căn cứ dã ngoại lưu động do người chơi dựng trên Sơn Hà Đồ, có thể dời vị trí để áp sát **Trại Man**, luyện sĩ khí bằng Lương kho trại và tiếp nhận **Đội quân** từ một **Thành trì** quản quân để xuất kích.
_Avoid_: Trại tạm, tent, camp (khi không phân biệt với **Trại Man**)

**Căn cứ**:
Đơn vị xuất quân trong **Bình Man**, bao gồm cả **Thành trì** và **Doanh trại** của người chơi.
_Avoid_: Base, node, danh sách thành (khi có cả **Doanh trại**)

**Khóa mục tiêu**:
Cơ chế giữ chỗ tạm thời cho một **Trại Man** đã được một **Căn cứ** chọn xuất kích nhằm tránh các **Căn cứ** khác trong cùng tài khoản đánh trùng mục tiêu.
_Avoid_: Lock, reserve node, đánh dấu bãi

**Ưu tiên Căn cứ gần nhất**:
Quy tắc phân quyền trong **Bình Man** đa căn cứ: khi nhiều **Căn cứ** cùng bao phủ một **Trại Man**, quyền xuất kích thuộc về **Căn cứ** có khoảng cách gần mục tiêu nhất.
_Avoid_: Ai quét trước đánh trước, tranh bãi

**Tướng Man tộc**:
Đạo quân tinh nhuệ có danh tướng chỉ huy xuất hiện trong trận đánh **Trại Man**, là đối tượng duy nhất có thể áp dụng lệnh **Bắt sống**.
_Avoid_: BOSS, elite mob, tướng dã ngoại

**Bắt sống**:
Mưu kế đặc biệt trong trận đánh **Trại Man** nhằm thu phục **Tướng Man tộc** về Võ Tướng Phủ khi thỏa điều kiện an toàn về chi phí Coin, sức chứa phủ và tỷ lệ quân địch còn lại.
_Avoid_: Cầm hoạch, capture skill, bắt tướng mù quáng

**Phù hiệu Man tộc**:
Vật phẩm bộ tộc thu được khi thắng **Trại Man**, dùng đổi Uy danh và **Quân giới** đặc biệt theo từng mốc hoặc bán lấy Vàng.
_Avoid_: Emblem, huy hiệu quái, man token

**Thời gian Hành quân**:
Thời lượng di chuyển một chiều từ **Căn cứ** tới mục tiêu trên Sơn Hà Đồ, tính theo khoảng cách và tốc độ trung bình gia quyền theo quân số của toàn bộ **Đội quân** xuất kích.
_Avoid_: travel time, march_s, thời gian đi bộ

**Gọi Man**:
Tác vụ tự động tìm **Trại Man** hoặc **Quân hội** đang rảnh trên Sơn Hà Đồ, tiêu hao **Man tộc lệnh** để kéo mục tiêu về ô đất trống sát **Căn cứ** (hoặc đánh ngay mục tiêu sẵn có trong bán kính gần) rồi xuất quân tiêu diệt, tách biệt khỏi **Bình Man**.
_Avoid_: Gọi dân, summon, kéo quái thủ công

**Man tộc lệnh**:
Đạo cụ tiêu hao trong Túi đồ dùng để dịch chuyển một **Trại Man** (hoặc **Quân hội** nếu máy chủ cho phép) chưa giao chiến về ô đất trống trên Sơn Hà Đồ, chia 3 bậc theo `token_tier` (*Sơ cấp* cho Lv.1–3 / Tuyết Khấu, *Trung cấp* cho Lv.4–5 / Hắc Phong Kỵ, *Cao cấp* cho Lv.6–7).
_Avoid_: Lệnh bài, token, bùa gọi, man-token

**Tài khoản Gọi hộ**:
Một **Hồ sơ Tài khoản** khác cùng máy chủ đã có phiên đăng nhập sẵn được chọn để tiêu hao **Man tộc lệnh** kéo mục tiêu về sát **Căn cứ** của tài khoản chính mà không fallback về túi đồ tài khoản chính.
_Avoid_: Acc phụ, clone, helper bot

**Vùng né Thành khác**:
Khoảng cách an toàn quanh **Thành trì** cấp 3 trở lên và mọi **Doanh trại** của người chơi khác (tự động miễn trừ các **Hồ sơ Tài khoản** cùng máy chủ trong danh bạ của công cụ), nơi **Gọi Man** tuyệt đối không kéo **Trại Man** hay **Quân hội** bằng **Man tộc lệnh**.
_Avoid_: Skip capital, anti-steal zone, vùng cấm kéo

## Hành trình Tân thủ

**Hành trình Tân thủ**:
Chuỗi 61 nhiệm vụ hướng dẫn tuần tự (6 chương, từ bước `01` đến `60`) cùng hướng dẫn nhập thành gắn với **Thành trì** chính, đưa người chơi từ lúc khai thành tới khi khởi công mở đại thành cấp 3.
_Avoid_: tutorial, quest tân thủ, auto newbie, nhiệm vụ chính tuyến

**Mốc Phồn vinh Tân thủ**:
Bốn mốc thưởng Phồn vinh một lần gắn với **Hành trình Tân thủ** (*Quan Phủ* cấp 10, *Nhà Dân* cấp 7, *Vật Tư Khố* cấp 7, *Trạm Vận Tải* cấp 7), mỗi mốc cộng 400 Phồn vinh để mở điều kiện nâng cấp **Thành trì** chính.
_Avoid_: beginner milestone, thành tựu tân thủ, mốc 400 điểm

**Đoàn khai thác**:
Nhóm dân công cử từ một **Thành trì** ra mỏ tài nguyên trên Sơn Hà Đồ để thu hoạch Lương, Gỗ, Đá hoặc Kim loại, có thể điều chỉnh quân số dân hoặc triệu hồi về thành.
_Avoid_: harvest crew, nhóm đào mỏ, đội đi mỏ
