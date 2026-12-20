from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.learning.catalog import install_catalog
from app.learning.service import give_teacher_code
from app.models import (
    Announcement,
    Assignment,
    AssignmentSubmission,
    Course,
    ScheduleEvent,
    StudentProject,
    TeacherCourse,
    User,
)
from app.seeds.demo_classroom import seed_demo_classroom


def seed_database(db: Session) -> None:
    if db.scalar(select(User).where(User.email == "teacher@thantrajnana.com")):
        return

    teacher = User(
        first_name="Prathiksha",
        last_name="Shetty",
        email="teacher@thantrajnana.com",
        password_hash=hash_password("Teacher@123"),
        role="TEACHER",
        avatar_initials="PS",
        headline="STEM Educator and Robotics Mentor",
        bio="I help students turn ideas into working software, IoT systems and robots.",
    )
    students = [
        User(
            first_name="Abhilash",
            last_name="Shetty",
            email="student@thantrajnana.com",
            password_hash=hash_password("Student@123"),
            role="STUDENT",
            avatar_initials="AS",
            headline="Young Innovator",
            bio="Learning web development, IoT and robotics one project at a time.",
        ),
        User(first_name="Aarav", last_name="Kumar", email="aarav@thantrajnana.com", password_hash=hash_password("Student@123"), role="STUDENT", avatar_initials="AK", headline="Web Explorer"),
        User(first_name="Diya", last_name="Sharma", email="diya@thantrajnana.com", password_hash=hash_password("Student@123"), role="STUDENT", avatar_initials="DS", headline="IoT Creator"),
        User(first_name="Rohan", last_name="Nair", email="rohan@thantrajnana.com", password_hash=hash_password("Student@123"), role="STUDENT", avatar_initials="RN", headline="Arduino Maker"),
        User(first_name="Meera", last_name="Iyer", email="meera@thantrajnana.com", password_hash=hash_password("Student@123"), role="STUDENT", avatar_initials="MI", headline="Robotics Learner"),
        User(first_name="Kabir", last_name="Singh", email="kabir@thantrajnana.com", password_hash=hash_password("Student@123"), role="STUDENT", avatar_initials="KS", headline="Future Engineer"),
        User(first_name="Isha", last_name="Patel", email="isha@thantrajnana.com", password_hash=hash_password("Student@123"), role="STUDENT", avatar_initials="IP", headline="Creative Coder"),
    ]
    db.add(teacher)
    db.add_all(students)
    db.flush()

    give_teacher_code(db, teacher)

    # The four courses and their 45 projects. Same order as the homework,
    # announcements and schedule below expect.
    install_catalog(db)
    by_slug = {course.slug: course for course in db.scalars(select(Course))}
    courses = [by_slug["web-development"], by_slug["iot"], by_slug["automation"], by_slug["robotics"]]
    for course in courses:
        db.add(TeacherCourse(teacher_id=teacher.id, course_id=course.id))
    db.flush()
    now = datetime.now(timezone.utc)

    assignments = [
        Assignment(
            course_id=courses[0].id,
            teacher_id=teacher.id,
            title="Responsive portfolio website",
            description="Create a personal portfolio with a hero section, project cards, responsive navigation and contact form.",
            due_at=now + timedelta(days=3),
            max_score=100,
        ),
        Assignment(
            course_id=courses[1].id,
            teacher_id=teacher.id,
            title="ESP32 climate dashboard",
            description="Read temperature and humidity values and display them on a browser dashboard over Wi-Fi.",
            due_at=now + timedelta(days=5),
            max_score=100,
        ),
        Assignment(
            course_id=courses[2].id,
            teacher_id=teacher.id,
            title="Arduino traffic light controller",
            description="Build and document a safe traffic-light state machine with pedestrian crossing support.",
            due_at=now - timedelta(days=2),
            max_score=100,
        ),
        Assignment(
            course_id=courses[3].id,
            teacher_id=teacher.id,
            title="Obstacle-avoiding rover",
            description="Create navigation logic using an ultrasonic sensor and dual motor driver.",
            due_at=now + timedelta(days=8),
            max_score=120,
        ),
    ]
    db.add_all(assignments)
    db.flush()

    submissions = [
        AssignmentSubmission(
            assignment_id=assignments[0].id,
            student_id=students[0].id,
            submission_text="I created the full portfolio with responsive navigation, project cards and accessible form labels.",
            project_url="https://example.com/demo-portfolio",
            status="SUBMITTED",
            submitted_at=now - timedelta(hours=4),
        ),
        AssignmentSubmission(
            assignment_id=assignments[2].id,
            student_id=students[0].id,
            submission_text="Traffic-light states are implemented with non-blocking millis timing and pedestrian input.",
            status="GRADED",
            score=88,
            feedback="Strong state-machine design. Add a short debounce explanation to the documentation.",
            submitted_at=now - timedelta(days=4),
            graded_at=now - timedelta(days=2),
        ),
        AssignmentSubmission(
            assignment_id=assignments[0].id,
            student_id=students[1].id,
            submission_text="Portfolio includes mobile navigation, skills section and three project case studies.",
            project_url="https://example.com/aarav-portfolio",
            status="SUBMITTED",
            submitted_at=now - timedelta(hours=7),
        ),
        AssignmentSubmission(
            assignment_id=assignments[1].id,
            student_id=students[2].id,
            submission_text="ESP32 publishes DHT22 readings every five seconds and the dashboard renders trend cards.",
            status="RESUBMITTED",
            submitted_at=now - timedelta(hours=12),
        ),
        AssignmentSubmission(
            assignment_id=assignments[2].id,
            student_id=students[3].id,
            submission_text="Completed the three-light sequence and added a push-button pedestrian mode.",
            status="SUBMITTED",
            submitted_at=now - timedelta(days=1),
        ),
        AssignmentSubmission(
            assignment_id=assignments[3].id,
            student_id=students[4].id,
            submission_text="Rover measures left and right distances before selecting the clearest turn direction.",
            project_url="https://example.com/meera-rover",
            status="GRADED",
            score=108,
            feedback="Excellent sensor scanning and clear explanation of motor control decisions.",
            submitted_at=now - timedelta(days=3),
            graded_at=now - timedelta(days=1),
        ),
    ]
    db.add_all(submissions)

    projects = [
        StudentProject(student_id=students[0].id, course_id=courses[0].id, title="My creative portfolio", description="Responsive portfolio generated with the web visual builder.", platform_type="WEB_BUILDER", status="IN_PROGRESS", progress_percent=78),
        StudentProject(student_id=students[0].id, course_id=courses[1].id, title="Smart climate monitor", description="ESP32 dashboard for temperature and humidity monitoring.", platform_type="ESP32_BUILDER", status="IN_PROGRESS", progress_percent=62),
        StudentProject(student_id=students[0].id, course_id=courses[2].id, title="Traffic light controller", description="Arduino state-machine project with pedestrian mode.", platform_type="ARDUINO_BUILDER", status="COMPLETED", progress_percent=100),
        StudentProject(student_id=students[0].id, course_id=courses[3].id, title="Obstacle avoiding rover", description="Two-wheel robot using ultrasonic navigation.", platform_type="ROBOTICS_BUILDER", status="IN_PROGRESS", progress_percent=35),
    ]
    db.add_all(projects)

    announcements = [
        Announcement(teacher_id=teacher.id, course_id=courses[0].id, title="Portfolio review clinic", body="Bring your current portfolio project to Thursday's live review. We will focus on mobile responsiveness and accessibility.", priority="HIGH", published_at=now - timedelta(hours=5)),
        Announcement(teacher_id=teacher.id, course_id=courses[1].id, title="ESP32 kit checklist", body="Please confirm that your DHT sensor, jumper wires and USB cable are ready before the next lab.", priority="NORMAL", published_at=now - timedelta(days=1)),
        Announcement(teacher_id=teacher.id, course_id=courses[3].id, title="Robotics challenge week", body="This week's optional challenge is to make your rover choose the direction with the greatest free distance.", priority="NORMAL", published_at=now - timedelta(days=2)),
        Announcement(teacher_id=teacher.id, course_id=None, title="Monthly showcase registrations open", body="Submit your best project for the Thanthrajnana student showcase before the end of this month.", priority="HIGH", published_at=now - timedelta(days=3)),
    ]
    db.add_all(announcements)

    schedule = [
        ScheduleEvent(owner_id=teacher.id, course_id=courses[0].id, title="Live portfolio review", event_type="LIVE_CLASS", starts_at=now + timedelta(days=1, hours=3), ends_at=now + timedelta(days=1, hours=4), meeting_url="https://meet.example.com/portfolio-review"),
        ScheduleEvent(owner_id=teacher.id, course_id=courses[1].id, title="ESP32 sensor lab", event_type="LAB", starts_at=now + timedelta(days=2, hours=2), ends_at=now + timedelta(days=2, hours=3, minutes=30), meeting_url="https://meet.example.com/esp32-lab"),
        ScheduleEvent(owner_id=teacher.id, course_id=courses[2].id, title="Arduino doubt-clearing session", event_type="MENTORING", starts_at=now + timedelta(days=4, hours=1), ends_at=now + timedelta(days=4, hours=2), meeting_url="https://meet.example.com/arduino-mentor"),
        ScheduleEvent(owner_id=teacher.id, course_id=courses[3].id, title="Robotics project checkpoint", event_type="PROJECT_REVIEW", starts_at=now + timedelta(days=6, hours=3), ends_at=now + timedelta(days=6, hours=4), meeting_url="https://meet.example.com/robotics-checkpoint"),
    ]
    db.add_all(schedule)
    db.commit()
    seed_demo_classroom(db)
