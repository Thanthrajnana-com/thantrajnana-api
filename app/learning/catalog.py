"""The four courses and their 45 projects.

``install_catalog`` is safe to run on every start. It creates what is missing and
refreshes titles and descriptions, but it never touches the video, notebook or
quiz of a project, so content loaded later is not overwritten.

The first time it runs on a database that still has the old placeholder
lessons, it also retires those: the courses are renamed in place (so their
students, assignments and certificates stay attached) and the lessons are
deleted.
"""

import re
from dataclasses import dataclass, field

from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Course, Project


@dataclass(frozen=True)
class ProjectDef:
    title: str
    description: str = ""
    section: str | None = None
    section_tools: str | None = None


@dataclass(frozen=True)
class CourseDef:
    slug: str
    legacy_slug: str | None
    title: str
    category: str
    short_description: str
    description: str
    platform_type: str
    accent: str
    level: str
    duration_weeks: int
    projects: list[ProjectDef] = field(default_factory=list)


def _plain(*titles: str) -> list[ProjectDef]:
    return [ProjectDef(title) for title in titles]


def _web(section: str, tools: str, items: list[tuple[str, str]]) -> list[ProjectDef]:
    return [ProjectDef(title, description, section, tools) for title, description in items]


CATALOG: list[CourseDef] = [
    CourseDef(
        slug="robotics",
        legacy_slug="robotics-with-arduino",
        title="Robotics",
        category="Robotics",
        short_description="Ten robot projects, from a line follower to a driverless car.",
        description=(
            "Build ten robots with motors, sensors and visual programming, from a line following "
            "robot to an autonomous driverless car."
        ),
        platform_type="ROBOTICS_BUILDER",
        accent="rose",
        level="Intermediate",
        duration_weeks=16,
        projects=_plain(
            "Defence Robot",
            "Autonomous Driverless Car",
            "AI Robot",
            "Edge Detecting Robot",
            "Object Avoiding Robot",
            "Pick and Place Robot",
            "Light Following Robot",
            "Line Following Robot",
            "Object Following Robot",
            "Remote Controlled Robot",
        ),
    ),
    CourseDef(
        slug="iot",
        legacy_slug="iot-with-esp32",
        title="IoT",
        category="IoT",
        short_description="Seven connected projects, from home automation to a smart cradle.",
        description=(
            "Connect sensors, Wi-Fi and cloud services with ESP32 and the Thanthrajnana IoT builder "
            "while you build seven connected projects."
        ),
        platform_type="ESP32_BUILDER",
        accent="cyan",
        level="Intermediate",
        duration_weeks=14,
        projects=_plain(
            "Vehicle Fall Detection",
            "Home Automation",
            "Automatic Gate Open/Close",
            "Automation Irrigation System",
            "Smart Cooker",
            "Smart Cradle",
            "QR Based Home Automation",
        ),
    ),
    CourseDef(
        slug="automation",
        legacy_slug="arduino-embedded-systems",
        title="Automation",
        category="Automation",
        short_description="Ten everyday automation projects, from a smart dustbin to a street light.",
        description=(
            "Learn digital electronics, sensors and actuators by building ten everyday automation "
            "projects with Arduino."
        ),
        platform_type="ARDUINO_BUILDER",
        accent="amber",
        level="Beginner",
        duration_weeks=12,
        projects=_plain(
            "Smart Parking System",
            "Smart Dustbin",
            "Smart Cloth Hanger",
            "Medicine Reminder",
            "Pushup Counter",
            "Theft Alert System",
            "Water Level Indicator",
            "Smart Wiper for Bus",
            "Clap Switch",
            "Street Light",
        ),
    ),
    CourseDef(
        slug="web-development",
        legacy_slug=None,
        title="Web Development",
        category="Software",
        short_description="Eighteen website projects, from a first page to apps that use live data.",
        description=(
            "Build eighteen websites in three steps: Beginner with HTML and CSS, Intermediate with "
            "HTML, CSS and JavaScript, and Advanced with APIs."
        ),
        platform_type="WEB_BUILDER",
        accent="violet",
        level="Beginner",
        duration_weeks=12,
        projects=(
            _web(
                "Beginner",
                "HTML + CSS",
                [
                    ("My Personal Profile Website", "Create a personal website with name, photo, hobbies, school, and interests."),
                    ("Restaurant Menu Website", "Display food items, prices, images, and restaurant details."),
                    ("My School Timetable", "Create a weekly timetable with subjects, periods, and timings."),
                    ("Travel Destination Website", "Showcase famous tourist places with images and descriptions."),
                    ("Digital Birthday Invitation", "Create an online birthday invitation with event details and location."),
                ],
            )
            + _web(
                "Intermediate",
                "HTML + CSS + JavaScript",
                [
                    ("Simple Calculator", "Perform addition, subtraction, multiplication, and division."),
                    ("Quiz Application", "Display multiple-choice questions and calculate the student's score."),
                    ("To-Do List Application", "Add tasks, mark tasks as completed, and delete tasks."),
                    ("Digital Clock", "Display the current date and time with automatic updates."),
                    ("Rock Paper Scissors Game", "Create a game where the user plays against the computer."),
                    ("Student Marks Calculator", "Calculate total marks, percentage, and grades."),
                    ("Typing Speed Test", "Calculate typing speed and accuracy."),
                ],
            )
            + _web(
                "Advanced",
                "HTML + CSS + JavaScript + APIs",
                [
                    ("Weather Application", "Display temperature, humidity, and weather conditions using a weather API."),
                    ("Currency Converter", "Convert Indian Rupees into different currencies using exchange-rate data."),
                    ("Library Management System", "Add books, search books, and manage borrowed book records."),
                    ("Mini E-commerce Website", "Display products, add items to a shopping cart, and calculate total prices."),
                    ("Student Attendance System", "Mark students present or absent and calculate attendance percentages."),
                    ("Smart Plant Monitoring Dashboard", "Display soil moisture, temperature, and plant watering status using sensor data."),
                ],
            )
        ),
    ),
]


def slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def _retire_lessons(db: Session) -> int:
    """Deletes the placeholder lessons of the old course layout. Returns rows removed."""
    # Through the session's own connection, so nothing it has not committed yet is disturbed.
    inspector = inspect(db.connection())
    removed = 0
    # Children first: progress, then lessons, then the modules that held them.
    for table in ("lesson_progress", "lessons", "course_modules"):
        if inspector.has_table(table):
            removed += db.execute(text(f"DELETE FROM {table}")).rowcount or 0
    return removed


def install_catalog(db: Session) -> dict[str, int]:
    """Creates or refreshes the courses and projects. Returns what changed."""
    created_projects = 0
    renamed_courses = 0

    for order, definition in enumerate(CATALOG, start=1):
        course = db.scalar(select(Course).where(Course.slug == definition.slug))
        if course is None and definition.legacy_slug:
            course = db.scalar(select(Course).where(Course.slug == definition.legacy_slug))
            if course is not None:
                renamed_courses += 1
        if course is None:
            course = Course(
                slug=definition.slug,
                level=definition.level,
                duration_weeks=definition.duration_weeks,
                duration=f"{definition.duration_weeks} weeks",
                title=definition.title,
                category=definition.category,
                description=definition.description,
                platform_type=definition.platform_type,
            )
            db.add(course)
        course.slug = definition.slug
        course.title = definition.title
        course.category = definition.category
        course.short_description = definition.short_description
        course.description = definition.description
        course.platform_type = definition.platform_type
        course.accent = definition.accent
        db.flush()

        existing = {project.slug: project for project in db.scalars(select(Project).where(Project.course_id == course.id))}
        for index, item in enumerate(definition.projects, start=1):
            slug = slugify(item.title)
            project = existing.get(slug)
            if project is None:
                project = Project(course_id=course.id, slug=slug, title=item.title)
                db.add(project)
                created_projects += 1
            project.title = item.title
            project.description = item.description
            project.section = item.section
            project.section_tools = item.section_tools
            project.order_no = index

    retired = _retire_lessons(db)
    db.flush()
    return {"projects_created": created_projects, "courses_renamed": renamed_courses, "lesson_rows_retired": retired}


def prepare_learning(db: Session) -> None:
    """Everything the project-based layout needs at start-up. Safe to repeat."""
    # Imported here: these modules import this one.
    from app.learning.service import ensure_teacher_codes, refresh_all_enrollments
    from app.seeds.demo_classroom import seed_demo_classroom

    result = install_catalog(db)
    ensure_teacher_codes(db)
    if result["lesson_rows_retired"]:
        recounted = refresh_all_enrollments(db)
        print(f"[learning] retired {result['lesson_rows_retired']} old lesson rows; recounted {recounted} enrollment(s)")
    if result["courses_renamed"] or result["projects_created"]:
        print(f"[learning] catalog: {result['courses_renamed']} course(s) renamed, {result['projects_created']} project(s) added")
    db.commit()
    if settings.demo_data_enabled and seed_demo_classroom(db):
        print("[learning] demo class created for the demo teacher")
